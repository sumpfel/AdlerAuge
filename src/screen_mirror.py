#!/usr/bin/env python3
"""Show the HDMI picture on the 3.5" TFT whenever no other program uses the screen.

Shows the desktop when it is on the active console, else the text console, scaled
to fit. When a program opens the screen (e.g. system_monitor.py), the mirror steps
aside, and it comes back when that program ends.

Run it at boot as a systemd service (options given here are kept for the service):
    sudo .venv/bin/python src/screen_mirror.py --install      # starts it now, too
    sudo .venv/bin/python src/screen_mirror.py --uninstall
    journalctl -u adlerauge-screen                            # its messages
Or try it by hand:
    sudo .venv/bin/python src/screen_mirror.py

Wiring: doc/wiring.md
"""

import argparse
import errno
import fcntl
import os
import re
import shlex
import signal
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageGrab

from display import ScreenLock, add_screen_arguments, screen_from_args

SERVICE = Path("/etc/systemd/system/adlerauge-screen.service")
FBIOGET_VSCREENINFO = 0x4600
X_RECHECK_S = 5.0     # how often to look for a (re)started desktop
IDLE_AFTER_S = 3.0    # no change for this long: look less often
X_SERVERS = ("Xorg", "X")


@dataclass
class XServer:
    display: str      # e.g. ":0"
    auth: str | None  # its -auth file, so root may connect
    vt: int | None    # the console it runs on, e.g. 7


def find_x_server() -> XServer | None:
    """The running desktop (X server), from its command line."""
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            args = [a.decode(errors="replace") for a in (proc / "cmdline").read_bytes().split(b"\0") if a]
        except OSError:
            continue
        if not args or Path(args[0]).name not in X_SERVERS:
            continue
        display = next((a for a in args[1:] if re.fullmatch(r":\d+", a)), ":0")
        auth = args[args.index("-auth") + 1] if "-auth" in args[:-1] else None
        vt = next((int(a[2:]) for a in args if re.fullmatch(r"vt\d+", a)), None)
        return XServer(display, auth, vt)
    return None


def active_console() -> int | None:
    try:
        return int(Path("/sys/class/tty/tty0/active").read_text().strip().removeprefix("tty"))
    except (OSError, ValueError):
        return None


def grab_framebuffer(device: str) -> Image.Image:
    """The text console, as it is on HDMI."""
    with open(device, "rb") as fb:
        info = fcntl.ioctl(fb, FBIOGET_VSCREENINFO, bytes(160))
        width, height, _, _, _, y_offset, bits = struct.unpack_from("7I", info)
        stride = int(Path(f"/sys/class/graphics/{Path(device).name}/stride").read_text())
        fb.seek(y_offset * stride)
        data = fb.read(height * stride)
    if bits == 32:
        return Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", stride, 1)
    if bits == 16:
        return Image.frombuffer("RGB", (width, height), data, "raw", "BGR;16", stride, 1)
    raise OSError(errno.EINVAL, f"{device}: {bits} bits per pixel are not supported")


class Source:
    """Where the picture comes from: the desktop if it is on the active console,
    else the text console."""

    def __init__(self, framebuffer: str):
        self.framebuffer = framebuffer
        self._x: XServer | None = None
        self._x_checked = -X_RECHECK_S
        self._last_error = None

    def grab(self) -> Image.Image:
        now = time.monotonic()
        if now - self._x_checked >= X_RECHECK_S:
            self._x, self._x_checked = find_x_server(), now
        x = self._x
        if x is not None and (x.vt is None or x.vt == active_console()):
            try:
                if x.auth:
                    os.environ["XAUTHORITY"] = x.auth
                return ImageGrab.grab(xdisplay=x.display)
            except OSError as exc:
                self._report(f"cannot grab the desktop {x.display}: {exc}")
        return grab_framebuffer(self.framebuffer)

    def _report(self, error: str) -> None:
        if error != self._last_error:  # once, not every frame
            print(error, file=sys.stderr, flush=True)
            self._last_error = error


def fit(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Scale to fit `size` and keep the shape; black bars fill the rest."""
    scale = min(size[0] / image.width, size[1] / image.height)
    w, h = max(1, round(image.width * scale)), max(1, round(image.height * scale))
    canvas = Image.new("RGB", size)
    canvas.paste(image.convert("RGB").resize((w, h), Image.Resampling.BOX),
                 ((size[0] - w) // 2, (size[1] - h) // 2))
    return canvas


def message(size: tuple[int, int], text: str) -> Image.Image:
    img = Image.new("RGB", size)
    ImageDraw.Draw(img).multiline_text((12, 12), text, fill=(200, 200, 200),
                                       font=ImageFont.load_default(16))
    return img


def mirror(screen, lock: ScreenLock, source: Source, fps: float, idle_fps: float) -> None:
    """Copy the picture until another program wants the screen."""
    last_change = time.monotonic()
    last_grab = None
    while True:
        start = time.monotonic()
        try:
            grab = source.grab()
        except OSError as exc:
            grab = message(screen.size, f"no picture:\n{exc}")
        # Comparing is much cheaper than scaling, so only scale what changed.
        if last_grab is None or last_grab.size != grab.size \
                or ImageChops.difference(last_grab, grab).getbbox() is not None:
            screen.show(fit(grab, screen.size))
            last_grab, last_change = grab, start
        idle = start - last_change > IDLE_AFTER_S
        next_frame = start + 1 / (idle_fps if idle else fps)
        while True:  # wait for the next frame, but step aside at once when asked
            if lock.wanted():
                return
            left = next_frame - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(left, 0.05))


# -------------------------------------------------------------------------------- main


def install(argv: list[str]) -> int:
    options = [a for a in argv if a != "--install"]
    command = shlex.join([sys.executable, str(Path(__file__).resolve()), *options])
    SERVICE.write_text(f"""[Unit]
Description=AdlerAuge: HDMI picture on the SPI screen

[Service]
ExecStart={command}
Restart=on-failure
RestartSec=10
Nice=5

[Install]
WantedBy=multi-user.target
""")
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", SERVICE.name], check=True)
    subprocess.run(["systemctl", "restart", SERVICE.name], check=True)
    print(f"Installed and started {SERVICE.name}: {command}")
    return 0


def uninstall() -> int:
    if SERVICE.exists():
        subprocess.run(["systemctl", "disable", "--now", SERVICE.name], check=False)
        SERVICE.unlink()
        subprocess.run(["systemctl", "daemon-reload"], check=True)
    print(f"Removed {SERVICE.name}.")
    return 0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Show the HDMI picture on the TFT while no other program uses it.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--fps", type=float, default=10.0, help="pictures per second while it changes")
    p.add_argument("--idle-fps", type=float, default=2.0,
                   help=f"pictures per second after {IDLE_AFTER_S:g} s without change")
    p.add_argument("--framebuffer", default="/dev/fb0", help="text console framebuffer")
    p.add_argument("--install", action="store_true",
                   help="run it at boot as systemd service (with the other options given)")
    p.add_argument("--uninstall", action="store_true", help="remove the systemd service")
    add_screen_arguments(p)
    args = p.parse_args(argv)
    if not 0.2 <= args.idle_fps <= args.fps <= 30:
        p.error("need 0.2 <= --idle-fps <= --fps <= 30")
    return args


def explain_error(exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    if code in (errno.EACCES, errno.EPERM):
        return f"{exc}\n  -> permission denied, start it with sudo"
    if code == errno.EBUSY:
        return f"{exc}\n  -> that pin is already used by another program, driver or overlay"
    if code == errno.ENOENT and "spidev" in str(exc):
        return (f"{exc}\n  -> SPI3 is off: add 'spi3-cs0-cs1-spidev' to the overlays= line in"
                " /boot/orangepiEnv.txt and reboot (see doc/wiring.md)")
    return str(exc)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    try:
        if args.install:
            return install(argv)
        if args.uninstall:
            return uninstall()
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"error: {explain_error(exc)}", file=sys.stderr)
        return 1
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(0))

    source = Source(args.framebuffer)
    try:
        lock = ScreenLock("screen_mirror")
        while True:
            lock.wait(on_wait=lambda holder: print(f"Waiting: the screen is used by {holder}.",
                                                   flush=True))
            with screen_from_args(args, lock=lock) as screen:
                print("Showing the HDMI picture.", flush=True)
                mirror(screen, lock, source, args.fps, args.idle_fps)
            print("A program takes the screen, waiting until it is done.", flush=True)
            lock.hand_over()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as exc:
        print(f"error: {explain_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
