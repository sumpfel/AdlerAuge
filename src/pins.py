"""The pins of the Orange Pi Zero 3W header: GPIO and hardware PWM.

This is the only module that talks to the hardware directly. The motors and the
sensor get their pins from here. Pins are given by their header number (1-40, see
doc/wiring.md) or by their GPIO name (e.g. "PB0"). On the Orange Pi this needs root.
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
    """

    def __init__(self, pin: int | str, *, open_drain: bool = False):
        from periphery import GPIO  # imported here so the dummy mode works without it

        name, chip, line = gpio_line(pin)
        self.label = f"pin {pin} ({name})" if str(pin).isdigit() else name
        self._idle = open_drain  # level to leave the pin at: let go (open drain) or low
        options = {"bias": "pull_up", "drive": "open_drain"} if open_drain else {}
        try:
            self._gpio = GPIO(chip, line, "high" if self._idle else "low",
                              label="adlerauge", **options)
        except OSError as exc:
            raise OSError(exc.errno, f"GPIO {self.label}: {exc.strerror or exc}") from exc

    def write(self, value: bool) -> None:
        self._gpio.write(value)

    def read(self) -> bool:
        return self._gpio.read()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._gpio.write(self._idle)
        self._gpio.close()


class PwmOutput:
    """One hardware PWM channel: /sys/class/pwm/pwmchip<chip>/pwm<channel>."""

    def __init__(self, chip: int, channel: int, freq_hz: float):
        from periphery import PWM

        self.label = f"pwmchip{chip}/pwm{channel}"
        self._enabled = False
        with self._step("export"):
            self._pwm = PWM(chip, channel)
        try:
            # A fresh channel has period 0, and then the kernel rejects every write to
            # "enable" (even 0). Only an already running channel needs disabling.
            with self._step("disable"):
                if self._pwm.enabled:
                    self._pwm.disable()
            period_ns = round(1e9 / freq_hz)
            with self._step("set period"):
                # The kernel rejects duty > period, so shrink a leftover duty first.
                if self._pwm.duty_cycle_ns > period_ns:
                    self._pwm.duty_cycle_ns = 0
                self._pwm.period_ns = period_ns
            self._make_polarity_normal()
        except BaseException:
            self._pwm.close()
            raise

    @contextlib.contextmanager
    def _step(self, what: str):
        """Add the channel and the failed step to sysfs errors."""
        try:
            yield
        except OSError as exc:
            raise OSError(exc.errno, f"{self.label}: {what} failed ({exc.strerror or exc})") from exc

    def _make_polarity_normal(self) -> None:
        # The Zero 3W driver starts channels as "inversed": that would turn a 1.5 ms pulse
        # into 18.5 ms, so refuse to run rather than drive the servo wrongly.
        try:
            polarity = self._pwm.polarity
        except OSError:
            return  # driver without polarity support: always normal
        if polarity != "normal":
            with self._step("set polarity to normal"):
                self._pwm.polarity = "normal"

    def set_pulse(self, pulse_us: float) -> None:
        with self._step("set duty cycle"):
            self._pwm.duty_cycle_ns = round(pulse_us * 1000)
        if not self._enabled:
            with self._step("enable"):
                self._pwm.enable()
            self._enabled = True

    def release(self) -> None:
        # A constant low signal (duty 0) releases the servo just like a disabled output.
        # The channel stays enabled on purpose: the Zero 3W driver disables it again on
        # unexport and logs an "unbalanced disables" kernel warning if it already was.
        if self._enabled:
            with self._step("set duty cycle"):
                self._pwm.duty_cycle_ns = 0

    def close(self) -> None:
        try:
            self.release()
        finally:
            self._pwm.close()  # unexports the channel, the driver switches it off


class DummyPin:
    """Stands in for a GpioPin or PwmOutput when there is no hardware."""

    def __init__(self, label: str):
        self.label = f"dummy {label}"

    def write(self, value: bool) -> None:
        pass

    def set_pulse(self, pulse_us: float) -> None:
        pass

    def release(self) -> None:
        pass

    def close(self) -> None:
        pass
