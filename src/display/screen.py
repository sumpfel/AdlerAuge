"""ILI9488 3.5" TFT with 480x320 pixels on SPI3, e.g. the KMRTM35018-SPI module.

Draw a picture with Pillow, then show() it. Only the areas that changed since the
last show() are sent, each in its own small box. The whole screen takes ~0.1 s at
40 MHz, a changed number a few ms.

How it talks: a command byte with DC low, then its data with DC high. Over SPI the
ILI9488 only takes 18-bit color: 3 bytes per pixel, of which it uses the top 6 bits.
So a Pillow "RGB" image goes out as it is. Nothing is ever read back, and the
display's SDO (MISO) stays unconnected.

Wiring: doc/wiring.md
"""

import argparse
import contextlib
import os
import struct
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops

from pins import GpioPin, gpio_line

from .sharing import BusLock, ScreenLock
from .spi import open_spi

SPI_DEVICE = "/dev/spidev3.0"  # SPI3, chip select 0 = header pin 24
TILE = 32  # changes are collected in tiles of this many pixels

# Memory access control (MADCTL) per rotation: swap rows and columns, mirror.
# The KMRTM35018's glass is mirrored compared to most ILI9488 boards: MY is flipped.
_MY, _MX, _MV, _BGR = 0x80, 0x40, 0x20, 0x08
ROTATIONS = {0: _MX | _MY, 90: _MV | _MY, 180: 0, 270: _MX | _MV}

# From LCDwiki's MSP3520 example, which is known to work with the KMRTM35018.
INIT_SEQUENCE = (
    (0xF7, "A9 51 2C 82"),  # adjust control 3
    (0xC0, "11 09"),        # power control 1
    (0xC1, "41"),           # power control 2
    (0xC5, "00 0A 80"),     # VCOM
    (0xB1, "B0 11"),        # frame rate
    (0xB4, "02"),           # inversion: 2 dot
    (0xB6, "02 22"),        # display function
    (0xB7, "C6"),           # entry mode
    (0xBE, "00 04"),        # HS lanes
    (0xE9, "00"),           # image function
    (0x3A, "66"),           # 18 bits per pixel, the only color depth over SPI
    (0xE0, "00 07 10 09 17 0B 41 89 4B 0A 0C 0E 18 1B 0F"),  # positive gamma
    (0xE1, "00 17 1A 04 0E 06 2F 45 43 02 0A 09 32 36 0F"),  # negative gamma
)
SWRESET, SLPIN, SLPOUT, INVON, DISPOFF, DISPON = 0x01, 0x10, 0x11, 0x21, 0x28, 0x29
CASET, PASET, RAMWR, MADCTL = 0x2A, 0x2B, 0x2C, 0x36


class Screen:
    """The TFT: draw a Pillow image of `size` pixels, then show() it.

    Opening it takes the screen over from the mirror (screen_mirror.py), closing it
    gives it back. If another program keeps the screen for more than wait_s, this
    raises ScreenBusy. Pins are header pin numbers (or GPIO names). Use None for
    reset_pin or backlight_pin if RESET or LED is wired to 3.3V.
    """

    def __init__(self, *, dc_pin: int | str = 29, reset_pin: int | str | None = 31,
                 backlight_pin: int | str | None = 33, rotation: int = 90,
                 spi_hz: int = 40_000_000, bgr: bool = True, invert: bool = False,
                 spi_device: str = SPI_DEVICE, name: str | None = None,
                 wait_s: float = 5.0, lock: ScreenLock | None = None):
        if rotation not in ROTATIONS:
            raise ValueError(f"rotation must be one of {sorted(ROTATIONS)}")
        self.size = (480, 320) if rotation in (90, 270) else (320, 480)
        self._madctl = ROTATIONS[rotation] | (_BGR if bgr else 0)
        self._invert = invert
        self._chunk = spi_chunk_size()
        self._reset = self._backlight = None
        self._closed = False
        stack = contextlib.ExitStack()
        try:
            if lock is None:  # else the caller already holds it
                lock = ScreenLock(name or Path(sys.argv[0]).stem)
                stack.callback(lock.close)
                lock.acquire(wait_s)
            self._bus = BusLock()
            stack.callback(self._bus.close)
            self._spi = open_spi(spi_device, spi_hz)
            stack.callback(self._spi.close)
            self._dc = GpioPin(dc_pin)
            stack.callback(self._dc.close)
            if reset_pin is not None:
                self._reset = GpioPin(reset_pin, idle_high=True)
                stack.callback(self._reset.close)
            if backlight_pin is not None:
                self._backlight = GpioPin(backlight_pin)
                stack.callback(self._backlight.close)
            self._start()
        except BaseException:
            stack.close()
            raise
        self._stack = stack

    def show(self, image: Image.Image, xy: tuple[int, int] = (0, 0)) -> bool:
        """Put `image` on the screen with its top-left corner at xy.

        Only what changed is sent. Returns False if nothing changed.
        """
        new = self.frame.copy()
        new.paste(image.convert("RGB") if image.mode != "RGB" else image, xy)
        boxes = changed_areas(ImageChops.difference(self.frame, new))
        for box in boxes:
            self._send(box, new.crop(box))
        self.frame = new
        return bool(boxes)

    def redraw(self) -> None:
        """Send the whole picture again."""
        self._send((0, 0, *self.size), self.frame)

    def backlight(self, on: bool) -> None:
        if self._backlight is not None:
            self._backlight.write(on)

    def close(self) -> None:
        """Switch the screen and its backlight off and free the pins."""
        if self._closed:
            return
        self._closed = True
        try:
            self.backlight(False)
            with self._bus:
                self._command(DISPOFF)
                self._command(SLPIN)
        except OSError:
            pass
        finally:
            self._stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _start(self) -> None:
        """Reset and set up the controller, clear the screen, then light it."""
        if self._reset is not None:
            self._reset.write(False)
            time.sleep(0.02)
            self._reset.write(True)
            time.sleep(0.01)
        with self._bus:
            self._command(SWRESET)  # also does the job when RESET is not wired
            time.sleep(0.15)
            for command, data in INIT_SEQUENCE:
                self._command(command, bytes.fromhex(data))
            self._command(MADCTL, bytes([self._madctl]))
            if self._invert:
                self._command(INVON)
            self._command(SLPOUT)
            time.sleep(0.12)
            self._command(DISPON)
        self.frame = Image.new("RGB", self.size)  # what the screen shows
        self.redraw()  # after power-on its memory holds random pixels
        self.backlight(True)

    def _command(self, command: int, data: bytes = b"") -> None:
        self._dc.write(False)
        os.write(self._spi.fd, bytes([command]))
        if data:
            self._dc.write(True)
            os.write(self._spi.fd, data)

    def _send(self, box: tuple[int, int, int, int], image: Image.Image) -> None:
        """Write `image` into the screen area box = (left, top, right, bottom)."""
        left, top, right, bottom = box
        pixels = memoryview(image.tobytes())
        with self._bus:
            self._command(CASET, struct.pack(">HH", left, right - 1))
            self._command(PASET, struct.pack(">HH", top, bottom - 1))
            self._command(RAMWR)
            self._dc.write(True)
            for start in range(0, len(pixels), self._chunk):
                os.write(self._spi.fd, pixels[start:start + self._chunk])


class DummyScreen:
    """Stands in for the Screen without hardware. Saves each new picture as a PNG
    file if save_to is given."""

    def __init__(self, rotation: int = 90, save_to: str | None = None):
        self.size = (480, 320) if rotation in (90, 270) else (320, 480)
        self.frame = Image.new("RGB", self.size)
        self.save_to = save_to

    def show(self, image: Image.Image, xy: tuple[int, int] = (0, 0)) -> bool:
        new = self.frame.copy()
        new.paste(image.convert("RGB"), xy)
        if ImageChops.difference(self.frame, new).getbbox() is None:
            return False
        self.frame = new
        if self.save_to:
            new.save(self.save_to)
        return True

    def redraw(self) -> None:
        pass

    def backlight(self, on: bool) -> None:
        pass

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        pass


def changed_areas(diff: Image.Image) -> list[tuple[int, int, int, int]]:
    """Boxes around the changed (non-black) pixels of `diff`.

    One box around everything would often be most of the screen, e.g. a clock in one
    corner and a number in another. Rewriting that much each time makes the screen
    flicker. So the changes are found tile by tile, and changed tiles next to each
    other in a row become one box.
    """
    whole = diff.getbbox()
    if whole is None:
        return []
    left0, top0, right0, bottom0 = whole
    boxes = []
    for top in range(top0 - top0 % TILE, bottom0, TILE):
        run = None
        for left in range(left0 - left0 % TILE, right0, TILE):
            box = diff.crop((left, top, left + TILE, top + TILE)).getbbox()
            if box is None:
                if run:
                    boxes.append(run)
                run = None
                continue
            box = (left + box[0], top + box[1], left + box[2], top + box[3])
            run = box if run is None else (min(run[0], box[0]), min(run[1], box[1]),
                                           max(run[2], box[2]), max(run[3], box[3]))
        if run:
            boxes.append(run)
    return boxes


def spi_chunk_size() -> int:
    """The biggest write spidev takes at once (its bufsiz), in whole 3-byte pixels.

    A pixel split between two writes could come out wrong, because the chip select
    goes high in between.
    """
    try:
        size = int(Path("/sys/module/spidev/parameters/bufsiz").read_text())
    except (OSError, ValueError):
        size = 4096
    return size - size % 3


# ------------------------------------------------- options shared by the programs


def _pin_or_none(text: str) -> str | None:
    if text.lower() == "none":
        return None
    try:
        gpio_line(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return text


def add_screen_arguments(parser: argparse.ArgumentParser) -> None:
    g = parser.add_argument_group("screen: ILI9488 3.5\" TFT on SPI3")
    g.add_argument("--dc-pin", type=_pin_or_none, default="29", help="header pin wired to DC/RS")
    g.add_argument("--reset-pin", type=_pin_or_none, default="31",
                   help="header pin wired to RESET (none = RESET is on 3.3V)")
    g.add_argument("--backlight-pin", type=_pin_or_none, default="33",
                   help="header pin wired to LED (none = LED is on 3.3V)")
    g.add_argument("--rotate", type=int, choices=(90, 270), default=90,
                   help="270 turns the picture upside down")
    g.add_argument("--spi-mhz", type=float, default=40.0,
                   help="SPI clock, lower it if the picture is garbled")
    g.add_argument("--rgb", action="store_true", help="swap red and blue")
    g.add_argument("--invert", action="store_true", help="invert the colors")


def screen_from_args(args: argparse.Namespace, **kwargs) -> Screen:
    if args.dc_pin is None:
        raise ValueError("--dc-pin is needed")
    return Screen(dc_pin=args.dc_pin, reset_pin=args.reset_pin,
                  backlight_pin=args.backlight_pin, rotation=args.rotate,
                  spi_hz=round(args.spi_mhz * 1e6), bgr=not args.rgb,
                  invert=args.invert, **kwargs)
