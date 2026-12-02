#!/usr/bin/env python3
"""Show the HDMI picture on the 3.5" TFT whenever no other program uses the screen,
and use its touch panel as the desktop's mouse: tap to click, drag to drag.

Shows the desktop when it is on the active console, else the text console, scaled
to fit. When a program opens the screen (e.g. system_monitor.py), the mirror steps
aside, and it comes back when that program ends.

Run it at boot as a systemd service (options given here are kept for the service):
    sudo .venv/bin/python src/screen_mirror.py --install      # starts it now, too
    sudo .venv/bin/python src/screen_mirror.py --uninstall
    journalctl -u adlerauge-screen                            # its messages
Or try it by hand:
    sudo .venv/bin/python src/screen_mirror.py

Calibrate the touch panel once with touch_calibrate.py.
Wiring: doc/wiring.md
"""

import argparse
import contextlib
import errno
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from display import (ScreenLock, add_screen_arguments, add_touch_arguments, screen_from_args,
                     touch_from_args)
from hdmi import XPointer, XServer, active_console, find_x_server, grab_desktop, grab_framebuffer

SERVICE = Path("/etc/systemd/system/adlerauge-screen.service")
X_RECHECK_S = 5.0     # how often to look for a (re)started desktop
IDLE_AFTER_S = 3.0    # no change for this long: look less often
CONSOLE_FPS = 2.0     # the text console: reading /dev/fb0 is slow (~45 ms)
TOUCH_POLL_S = 0.01
RELEASE_AFTER = 3     # polls without touch before the mouse button goes up


_reported: dict[str, str] = {}


def report(message: str) -> None:
    """Print a problem once, not again every frame."""
    key = message.split(":")[0]
    if _reported.get(key) != message:
        print(message, file=sys.stderr, flush=True)
        _reported[key] = message


class Source:
    """Where the picture comes from: the desktop if it is on the active console,
    else the text console.

    While the desktop starts, crashes or restarts, the text console is left alone:
    reading /dev/fb0 then can help the vendor display driver hang (seen 2026-12-02).
    """

    def __init__(self, framebuffer: str):
        self.framebuffer = framebuffer
        self.desktop: XServer | None = None  # set while the desktop is shown
        self._x: XServer | None = None
        self._manager = False
        self._x_checked = -X_RECHECK_S

    def grab(self) -> Image.Image:
        """Raises OSError while there is nothing to show."""
        now = time.monotonic()
        if now - self._x_checked >= X_RECHECK_S:
            (self._x, self._manager), self._x_checked = find_x_server(), now
        self.desktop = None
        x = self._x
        if x is not None and (x.vt is None or x.vt == active_console()):
            try:
                image = grab_desktop(x)
            except OSError as exc:
                report(f"cannot grab the desktop: {x.display}: {exc}")
                raise OSError(errno.EAGAIN, "waiting for the desktop") from exc
            self.desktop = x
            return image
        if x is None and self._manager:
            raise OSError(errno.EAGAIN, "waiting for the desktop to start")
        return grab_framebuffer(self.framebuffer)


@dataclass(frozen=True)
class View:
    """What the screen shows: a picture of source_size, scaled into box."""
    source_size: tuple[int, int]
    box: tuple[int, int, int, int]  # left, top, width, height on the screen
    desktop: XServer | None         # None: not the desktop

    def to_source(self, x: int, y: int) -> tuple[int, int]:
        left, top, w, h = self.box
        sw, sh = self.source_size
        return (min(max(round((x - left) * sw / w), 0), sw - 1),
                min(max(round((y - top) * sh / h), 0), sh - 1))


def placement(size: tuple[int, int], screen: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where a picture of `size` goes on the screen: as big as fits, centered."""
    scale = min(screen[0] / size[0], screen[1] / size[1])
    w, h = max(1, round(size[0] * scale)), max(1, round(size[1] * scale))
    return (screen[0] - w) // 2, (screen[1] - h) // 2, w, h


def fit(image: Image.Image, screen: tuple[int, int]) -> Image.Image:
    """Scale to fit the screen and keep the shape; black bars fill the rest."""
    left, top, w, h = placement(image.size, screen)
    canvas = Image.new("RGB", screen)
    canvas.paste(image.convert("RGB").resize((w, h), Image.Resampling.BOX), (left, top))
    return canvas


def message(size: tuple[int, int], text: str) -> Image.Image:
    img = Image.new("RGB", size)
    ImageDraw.Draw(img).multiline_text((12, 12), text, fill=(200, 200, 200),
                                       font=ImageFont.load_default(16))
    return img


class TouchMouse:
    """Turns touches on the TFT into mouse moves and clicks on the desktop.

    Runs in its own thread, so the touch reacts while a picture is being prepared.
    """

    def __init__(self, touch):
        self.touch = touch
        self.view: View | None = None  # set by the mirror for every picture
        self._pointer: XPointer | None = None
        self._pressed = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="touch", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        if self._pointer is not None:
            if self._pressed:
                self._pointer.button(False)
            self._pointer.close()

    def _run(self) -> None:
        misses = 0
        while not self._stop.wait(TOUCH_POLL_S):
            try:
                point = self.touch.read()
            except OSError as exc:
                report(f"touch: {exc}")
                continue
            view = self.view
            pointer = None
            if point is not None and view is not None and view.desktop is not None:
                pointer = self._pointer_for(view.desktop)
            if pointer is not None:
                misses = 0
                pointer.move(*view.to_source(*point))
                if not self._pressed:
                    pointer.button(True)
                    self._pressed = True
            elif self._pressed:
                misses += 1  # a resistive panel loses contact for a moment now and then
                if misses >= RELEASE_AFTER:
                    self._pointer.button(False)
                    self._pressed = False

    def _pointer_for(self, desktop: XServer) -> XPointer | None:
        if self._pointer is not None and self._pointer.server == desktop:
            return self._pointer
        if self._pointer is not None:
            self._pointer.close()
            self._pointer, self._pressed = None, False
        try:
            self._pointer = XPointer(desktop)
        except OSError as exc:
            report(f"touch: {exc}")
        return self._pointer


@contextlib.contextmanager
def touch_mouse(args: argparse.Namespace, screen):
    """The touch panel as mouse, or None if it is off or not there."""
    if args.no_touch:
        yield None
        return
    try:
        touch = touch_from_args(args, screen)
    except (OSError, ValueError) as exc:
        report(f"touch off: {exc}")
        yield None
        return
    if not touch.calibrated:
        report("touch: not calibrated yet, run touch_calibrate.py")
    bridge = TouchMouse(touch)
    try:
        yield bridge
    finally:
        bridge.close()
        touch.close()


def mirror(screen, lock: ScreenLock, source: Source, fps: float, idle_fps: float,
           mouse: TouchMouse | None) -> None:
    """Copy the picture until another program wants the screen."""
    last_change = time.monotonic()
    last_grab = None
    while True:
        start = time.monotonic()
        try:
            grab = source.grab()
            desktop = source.desktop
        except OSError as exc:
            grab, desktop = message(screen.size, f"no picture:\n{exc.strerror or exc}"), None
        # Comparing is much cheaper than scaling, so only scale what changed.
        if last_grab is None or last_grab.size != grab.size \
                or ImageChops.difference(last_grab, grab).getbbox() is not None:
            screen.show(fit(grab, screen.size))
            last_grab, last_change = grab, start
        if mouse is not None:
            mouse.view = View(grab.size, placement(grab.size, screen.size), desktop)
        idle = start - last_change > IDLE_AFTER_S
        rate = idle_fps if idle else fps if desktop else min(fps, CONSOLE_FPS)
        next_frame = start + 1 / rate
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
    add_touch_arguments(p, with_switch=True)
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
            with screen_from_args(args, lock=lock) as screen, touch_mouse(args, screen) as mouse:
                print("Showing the HDMI picture.", flush=True)
                mirror(screen, lock, source, args.fps, args.idle_fps, mouse)
            print("A program takes the screen, waiting until it is done.", flush=True)
            lock.hand_over()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as exc:
        print(f"error: {explain_error(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
