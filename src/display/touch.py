"""XPT2046 resistive touch controller of the TFT module, on the same SPI wires.

T_CS is a GPIO pin, like the SD card's chip select, so /dev/spidev3.1 is only used for
the clock. T_IRQ goes low while the screen is pressed, so checking for a touch costs
nothing on the SPI wires.

The controller measures 0-4095 along both plates of the panel. The calibration made by
touch_calibrate.py turns that into screen pixels. It is saved in touch-calibration.json
in the project folder.

Open the Screen first, then the Touch: the mirror (screen_mirror.py) lets go of the
touch pins when it hands over the screen.

    touch = Touch()
    point = touch.read()   # (x, y) in screen pixels, or None while not pressed

Wiring: doc/wiring.md
"""

import contextlib
import json
import statistics
from pathlib import Path

from pins import GpioInput, GpioPin

from .sharing import BusLock
from .spi import open_spi, transfer

SPI_DEVICE = "/dev/spidev3.1"
SPI_HZ = 1_000_000  # the XPT2046 takes at most 2.5 MHz
CALIBRATION_FILE = Path(__file__).resolve().parents[2] / "touch-calibration.json"

# Control bytes: measure X, Y, or the pressure (Z1, Z2), 12 bit, differential, and
# power down between measurements with T_IRQ on.
READ_X, READ_Y, READ_Z1, READ_Z2 = 0xD0, 0x90, 0xB0, 0xC0
SAMPLES = 5           # per axis, the median counts
PRESSURE_MIN = 400    # lighter touches give jumpy positions


class Touch:
    """The touch panel. read() returns where it is pressed, in screen pixels."""

    def __init__(self, cs_pin: int | str = 37, irq_pin: int | str | None = 36, *,
                 size: tuple[int, int] = (480, 320), rotation: int = 90,
                 spi_device: str = SPI_DEVICE, calibration_file: Path = CALIBRATION_FILE):
        self.size = size
        self.rotation = rotation
        self.calibration = load_calibration(calibration_file, size, rotation)
        self._irq = None
        stack = contextlib.ExitStack()
        try:
            self._cs = GpioPin(cs_pin, idle_high=True)
            stack.callback(self._cs.close)
            if irq_pin is not None:
                self._irq = GpioInput(irq_pin)
                stack.callback(self._irq.close)
            self._bus = BusLock()
            stack.callback(self._bus.close)
            self._spi = open_spi(spi_device, SPI_HZ)
            stack.callback(self._spi.close)
        except BaseException:
            stack.close()
            raise
        self._stack = stack

    @property
    def calibrated(self) -> bool:
        return self.calibration is not None

    def read(self) -> tuple[int, int] | None:
        """Where the screen is pressed, in pixels, or None."""
        raw = self.read_raw()
        if raw is None:
            return None
        x, y = to_screen(self.calibration or default_calibration(self.size), raw)
        return (min(max(round(x), 0), self.size[0] - 1),
                min(max(round(y), 0), self.size[1] - 1))

    def read_raw(self) -> tuple[float, float] | None:
        """The controller's own position (0-4095 per plate), or None if not pressed."""
        if self._irq is not None and self._irq.read():  # high = not pressed
            return None
        commands = ([READ_Z1, READ_Z2] + [READ_X] * SAMPLES + [READ_Y] * SAMPLES
                    + [READ_Z1, READ_Z2])
        with self._bus:
            self._cs.write(False)
            try:
                answer = transfer(self._spi, b"".join(bytes([c, 0, 0]) for c in commands), SPI_HZ)
            finally:
                self._cs.write(True)
        values = [(answer[i + 1] << 8 | answer[i + 2]) >> 3 & 0xFFF
                  for i in range(0, len(answer), 3)]
        z1, z2, *positions, z1_end, z2_end = values
        # Pressed at the start and still at the end, else the positions are half-made.
        # A real press always gives z2 > z1; equal values mean nothing answers.
        if not (z1 < z2 and z1_end < z2_end) \
                or min(z1 + 4095 - z2, z1_end + 4095 - z2_end) < PRESSURE_MIN:
            return None
        return (statistics.median(positions[:SAMPLES]),
                statistics.median(positions[SAMPLES:]))

    def close(self) -> None:
        self._stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ------------------------------------------------------------------- calibration
# A calibration is two rows (a, b, c): screen x = a*raw_x + b*raw_y + c, the same for y.
# That covers any turn or mirroring of the panel against the picture.


def default_calibration(size: tuple[int, int]) -> dict:
    """A rough guess until touch_calibrate.py has run."""
    return {"x": [size[0] / 4096, 0, 0], "y": [0, size[1] / 4096, 0]}


def to_screen(calibration: dict, raw: tuple[float, float]) -> tuple[float, float]:
    rx, ry = raw
    (a, b, c), (d, e, f) = calibration["x"], calibration["y"]
    return a * rx + b * ry + c, d * rx + e * ry + f


def fit_calibration(raw: list[tuple[float, float]], screen: list[tuple[float, float]]) -> dict:
    """The calibration that best maps the raw points onto the screen points (at least 3)."""
    def fit(targets):  # least squares for t = a*rx + b*ry + c
        rows = [(rx, ry, 1.0) for rx, ry in raw]
        m = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
        v = [sum(r[i] * t for r, t in zip(rows, targets)) for i in range(3)]
        return solve3(m, v)

    return {"x": fit([p[0] for p in screen]), "y": fit([p[1] for p in screen])}


def solve3(m: list[list[float]], v: list[float]) -> list[float]:
    """Solve the 3x3 system m * x = v (Cramer's rule)."""
    def det(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
                - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))

    d = det(m)
    if abs(d) < 1e-9:
        raise ValueError("the touch points lie on one line, try again")
    return [det([[v[r] if c == col else m[r][c] for c in range(3)] for r in range(3)]) / d
            for col in range(3)]


def save_calibration(calibration: dict, size: tuple[int, int], rotation: int,
                     path: Path = CALIBRATION_FILE) -> None:
    path.write_text(json.dumps({"size": list(size), "rotation": rotation, **calibration},
                               indent=2) + "\n")


def load_calibration(path: Path, size: tuple[int, int], rotation: int) -> dict | None:
    """The saved calibration for this screen size and rotation, or None."""
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if tuple(saved.get("size", ())) != tuple(size):
        return None
    calibration = {"x": saved["x"], "y": saved["y"]}
    if saved.get("rotation") == rotation:
        return calibration
    if (saved.get("rotation", 0) - rotation) % 360 == 180:  # turned upside down
        (a, b, c), (d, e, f) = calibration["x"], calibration["y"]
        return {"x": [-a, -b, size[0] - 1 - c], "y": [-d, -e, size[1] - 1 - f]}
    return None


# ------------------------------------------------- options shared by the programs


def add_touch_arguments(parser, with_switch: bool = False) -> None:
    from .screen import _pin_or_none

    g = parser.add_argument_group("touch: XPT2046 on SPI3")
    g.add_argument("--touch-cs-pin", type=_pin_or_none, default="37",
                   help="header pin wired to T_CS")
    g.add_argument("--touch-irq-pin", type=_pin_or_none, default="36",
                   help="header pin wired to T_IRQ (none = not wired)")
    if with_switch:
        g.add_argument("--no-touch", action="store_true", help="ignore the touch panel")


def touch_from_args(args, screen) -> Touch:
    if args.touch_cs_pin is None:
        raise ValueError("--touch-cs-pin is needed")
    return Touch(args.touch_cs_pin, args.touch_irq_pin, size=screen.size, rotation=args.rotate)
