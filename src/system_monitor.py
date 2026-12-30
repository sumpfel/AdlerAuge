#!/usr/bin/env python3
"""Show the state of the Orange Pi on the 3.5" TFT, updated every second:
CPU, RAM, SD card, GPU and temperatures.

While it runs it has the screen. The HDMI mirror (screen_mirror.py) steps aside and
comes back when this program ends.

Examples:
    sudo .venv/bin/python src/system_monitor.py
    sudo .venv/bin/python src/system_monitor.py --rotate 270
    .venv/bin/python src/system_monitor.py --dummy     # no hardware, writes the picture to a PNG

Wiring: doc/wiring.md
"""

import argparse
import contextlib
import errno
import signal
import socket
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from display import DummyScreen, ScreenBusy, add_screen_arguments, screen_from_args
from sysinfo import SystemStats, Usage

DUMMY_PNG = "/tmp/adlerauge-screen.png"

BACKGROUND = (11, 15, 20)
TILE = (26, 32, 41)
TEXT = (232, 236, 240)
DIM = (128, 140, 153)
BAR_EMPTY = (48, 57, 69)
GREEN, YELLOW, RED = (70, 190, 95), (235, 185, 50), (245, 85, 75)

FONT_DIRS = ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF", "/usr/share/fonts/dejavu")


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for folder in FONT_DIRS:
        if (Path(folder) / name).exists():
            return ImageFont.truetype(str(Path(folder) / name), size)
    return ImageFont.load_default(size)


def level_color(value: float, warn: float, alarm: float) -> tuple[int, int, int]:
    return RED if value >= alarm else YELLOW if value >= warn else GREEN


def gb(n: int) -> str:
    return f"{n / 1e9:.1f}" if n < 100e9 else f"{n / 1e9:.0f}"


def duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


class Dashboard:
    """Draws the 480x320 picture: a header and five tiles."""

    def __init__(self, size: tuple[int, int]):
        self.size = size
        self.f_small = font(12)
        self.f_label = font(13, bold=True)
        self.f_text = font(15)
        self.f_head = font(17, bold=True)
        self.f_big = font(34, bold=True)
        self.f_value = font(13, bold=True)
        self.hostname = socket.gethostname()

    def draw(self, stats: SystemStats) -> Image.Image:
        img = Image.new("RGB", self.size, BACKGROUND)
        d = ImageDraw.Draw(img)
        width = self.size[0]
        d.text((8, 6), self.hostname, font=self.f_head, fill=TEXT)
        d.text((width - 8, 6), time.strftime("%H:%M:%S"), font=self.f_head, fill=TEXT, anchor="ra")
        info = f"{stats.ip or 'offline'}   up {duration(stats.uptime_s)}"
        d.text((width // 2 + 10, 15), info, font=self.f_small, fill=DIM, anchor="mm")

        col_w, gap = (width - 4 * 6) // 3, 6
        cols = [gap + i * (col_w + gap) for i in range(3)]
        self.cpu(d, cols[0], 32, col_w, 140, stats)
        self.usage(d, cols[1], 32, col_w, 140, "RAM", stats.ram,
                   f"swap {gb(stats.swap.used)} / {gb(stats.swap.total)} GB")
        self.usage(d, cols[2], 32, col_w, 140, "SD CARD", stats.disk,
                   f"{gb(stats.disk.total - stats.disk.used)} GB free")
        self.gpu(d, cols[0], 178, col_w, 136, stats)
        self.heat(d, cols[1], 178, 2 * col_w + gap, 136, stats)
        return img

    def tile(self, d, x, y, w, h, title, note=""):
        d.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=8, fill=TILE)
        d.text((x + 10, y + 8), title, font=self.f_label, fill=DIM)
        if note:
            d.text((x + w - 10, y + 9), note, font=self.f_small, fill=DIM, anchor="ra")

    def bar(self, d, x, y, w, h, percent, color):
        d.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=h // 2, fill=BAR_EMPTY)
        filled = round(w * min(100.0, max(0.0, percent)) / 100)
        if filled >= h:  # a rounded bar shorter than its height looks broken
            d.rounded_rectangle((x, y, x + filled - 1, y + h - 1), radius=h // 2, fill=color)

    def big(self, d, x, y, value: float | None, unit="%", warn=60.0, alarm=85.0):
        if value is None:
            d.text((x, y), "--", font=self.f_big, fill=DIM)
        else:
            d.text((x, y), f"{value:.0f}{unit}", font=self.f_big,
                   fill=level_color(value, warn, alarm))

    def cpu(self, d, x, y, w, h, stats: SystemStats):
        self.tile(d, x, y, w, h, "CPU", f"load {stats.load:.2f}")
        self.big(d, x + 10, y + 26, stats.cpu_percent)
        for i, cluster in enumerate(stats.clusters[:2]):
            ghz = f"{cluster.ghz:.2f} GHz" if cluster.ghz else "?"
            d.text((x + 10, y + 68 + 15 * i), f"{len(cluster.cores)}x {cluster.name}",
                   font=self.f_small, fill=DIM)
            d.text((x + w - 10, y + 68 + 15 * i), ghz, font=self.f_small, fill=TEXT, anchor="ra")
        cores = stats.core_percent
        if cores:  # one small bar per core
            inner, gap = w - 20, 3
            bar_w = (inner - gap * (len(cores) - 1)) / len(cores)
            top, bottom = y + 104, y + h - 10
            for i, percent in enumerate(cores):
                left = x + 10 + i * (bar_w + gap)
                d.rectangle((left, top, left + bar_w - 1, bottom), fill=BAR_EMPTY)
                level = bottom - (bottom - top) * min(100.0, percent) / 100
                if percent >= 1:
                    d.rectangle((left, level, left + bar_w - 1, bottom),
                                fill=level_color(percent, 60, 85))

    def usage(self, d, x, y, w, h, title, usage: Usage, note: str):
        self.tile(d, x, y, w, h, title)
        self.big(d, x + 10, y + 26, usage.percent if usage.total else None)
        d.text((x + 10, y + 70), f"{gb(usage.used)} / {gb(usage.total)} GB",
               font=self.f_text, fill=TEXT)
        self.bar(d, x + 10, y + 96, w - 20, 10, usage.percent, level_color(usage.percent, 70, 90))
        d.text((x + 10, y + 115), note, font=self.f_small, fill=DIM)

    def gpu(self, d, x, y, w, h, stats: SystemStats):
        temp = stats.temperatures.get("GPU")
        self.tile(d, x, y, w, h, "GPU")
        self.big(d, x + 10, y + 26, stats.gpu_percent)
        if temp is not None:
            d.text((x + 10, y + 70), f"{temp:.1f} °C", font=self.f_text,
                   fill=level_color(temp, 60, 75))
        if not stats.gpu_driver:
            note = "driver not loaded"
        elif stats.gpu_mhz:
            note = f"{stats.gpu_mhz:.0f} MHz"
        else:
            note = "load not available"
        d.text((x + 10, y + 96), note, font=self.f_small, fill=DIM)

    def heat(self, d, x, y, w, h, stats: SystemStats):
        fan = f"fan {stats.fan_percent:.0f}%" if stats.fan_percent is not None else ""
        self.tile(d, x, y, w, h, "HEAT", fan)
        for i, (name, temp) in enumerate(list(stats.temperatures.items())[:6]):
            row = y + 30 + 17 * i
            d.text((x + 10, row), name, font=self.f_small, fill=DIM)
            d.text((x + w - 10, row), f"{temp:.0f} °C", font=self.f_value,
                   fill=level_color(temp, 60, 75), anchor="ra")


# -------------------------------------------------------------------------------- main


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Show CPU, RAM, SD card, GPU and temperatures on the TFT.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--dummy", nargs="?", const=DUMMY_PNG, metavar="PNG",
                   help=f"no hardware: write the picture to this file (default {DUMMY_PNG})")
    p.add_argument("--interval", type=float, default=1.0, help="seconds between updates")
    add_screen_arguments(p)
    args = p.parse_args(argv)
    if not 0.2 <= args.interval <= 60:
        p.error("--interval must be 0.2-60 seconds")
    return args


def explain_error(exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    if isinstance(exc, ImportError):
        return f"{exc}\n  -> run ./setup.sh and start the script with .venv/bin/python"
    if code in (errno.EACCES, errno.EPERM):
        return f"{exc}\n  -> permission denied, start it with sudo: sudo .venv/bin/python {sys.argv[0]}"
    if code == errno.EBUSY:
        return f"{exc}\n  -> that pin is already used by another program, driver or overlay"
    if code == errno.ENOENT and "spidev" in str(exc):
        return (f"{exc}\n  -> SPI3 is off: add 'spi3-cs0-cs1-spidev' to the overlays= line in"
                " /boot/orangepiEnv.txt and reboot (see doc/wiring.md)")
    return str(exc)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(0))

    with contextlib.ExitStack() as stack:
        try:
            if args.dummy:
                screen = DummyScreen(args.rotate, save_to=args.dummy)
            else:
                screen = stack.enter_context(screen_from_args(args, name="system_monitor"))
        except (OSError, ScreenBusy, ImportError, ValueError) as exc:
            print(f"error: cannot start: {explain_error(exc)}", file=sys.stderr)
            return 1

        stats = SystemStats()
        dashboard = Dashboard(screen.size)
        if args.dummy:
            print(f"Writing the picture to {args.dummy}, Ctrl+C to stop.")
        try:
            while True:
                stats.update()
                screen.show(dashboard.draw(stats))
                time.sleep(args.interval - time.time() % args.interval)  # on the second
        except KeyboardInterrupt:
            pass
        except OSError as exc:
            print(f"error: {explain_error(exc)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
