"""GPIO pins of the Orange Pi Zero 3W header.

Pins are given by their header number (1-40, see doc/wiring.md) or by their GPIO
name (e.g. "PB0").
"""

import contextlib
import re

# Header pin -> GPIO name on the Orange Pi Zero 3W (from `gpio readall`).
HEADER_PINS = {
    3: "PB3", 5: "PB2", 7: "PB4", 8: "PB9", 10: "PB10", 11: "PB0", 12: "PB5", 13: "PB1",
    15: "PE11", 16: "PL2", 18: "PL3", 19: "PE2", 21: "PE3", 22: "PD0", 23: "PE1",
    24: "PE0", 26: "PE4", 27: "PL5", 28: "PL4", 29: "PE12", 31: "PE13", 32: "PD1",
    33: "PD3", 35: "PB6", 36: "PD2", 37: "PD4", 38: "PB8", 40: "PB7",
}


def gpio_line(pin: int | str) -> tuple[str, str, int]:
    """Header pin (e.g. 11) or GPIO name (e.g. "PB0") -> (GPIO name, chip device, line)."""
    if isinstance(pin, int) or str(pin).isdigit():
        name = HEADER_PINS.get(int(pin))
        if name is None:
            raise ValueError(f"header pin {pin} is not a GPIO pin")
    else:
        name = str(pin).upper()
    match = re.fullmatch(r"P([A-Z])(\d{1,2})", name)
    if not match or int(match[2]) > 31:
        raise ValueError(f"not a GPIO name: {pin!r} (use a header pin like 11 or a name like PB0)")
    number = (ord(match[1]) - ord("A")) * 32 + int(match[2])
    # Zero 3W: gpiochip0 = 2000000.pinctrl (PA..PK, lines 0-351), gpiochip1 = 7025000.pinctrl (PL..)
    if number < 352:
        return name, "/dev/gpiochip0", number
    return name, "/dev/gpiochip1", number - 352


class GpioPin:
    """One GPIO pin as an output.

    open_drain=True makes a data line that can also be read, e.g. for a sensor:
    write(False) pulls the line low, write(True) lets go of it, and a pull-up
    resistor brings it back high unless the other side holds it low.

    idle_high=True starts the pin high and sets it high again on close, e.g. for an
    active-low reset or chip select.
    """

    def __init__(self, pin: int | str, *, open_drain: bool = False, idle_high: bool = False):
        self._idle = open_drain or idle_high  # level at start and after close
        options = {"bias": "pull_up", "drive": "open_drain"} if open_drain else {}
        self._gpio, self.label = _open_line(pin, "high" if self._idle else "low", **options)

    def write(self, value: bool) -> None:
        self._gpio.write(value)

    def read(self) -> bool:
        return self._gpio.read()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._gpio.write(self._idle)
        self._gpio.close()


class GpioInput:
    """One GPIO pin as an input, with the pull-up on: reads high unless something
    pulls it low (e.g. the touch controller's IRQ while the screen is pressed)."""

    def __init__(self, pin: int | str):
        self._gpio, self.label = _open_line(pin, "in", bias="pull_up")

    def read(self) -> bool:
        return self._gpio.read()

    def close(self) -> None:
        self._gpio.close()


def _open_line(pin: int | str, direction: str, **options):
    """Request one GPIO line. Returns (periphery GPIO, label for messages)."""
    from periphery import GPIO  # imported here so the dummy mode works without it

    name, chip, line = gpio_line(pin)
    label = f"pin {pin} ({name})" if str(pin).isdigit() else name
    try:
        return GPIO(chip, line, direction, label="adlerauge", **options), label
    except OSError as exc:
        raise OSError(exc.errno, f"GPIO {label}: {exc.strerror or exc}") from exc
