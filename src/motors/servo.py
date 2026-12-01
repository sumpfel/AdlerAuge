"""Tilt: SG90 micro servo on a hardware PWM output."""


class Servo:
    """Servo positioned by pulse width in microseconds (SG90: about 1000-2000 us)."""

    def __init__(self, output, min_us: float, max_us: float, center_us: float,
                 invert: bool = False):
        self.output = output  # a pins.PwmOutput
        self.min_us = min_us
        self.max_us = max_us
        self.center_us = center_us
        self.invert = invert
        self.pulse_us = center_us
        self.holding = False

    def goto(self, pulse_us: float) -> None:
        self.pulse_us = min(self.max_us, max(self.min_us, pulse_us))
        self.output.set_pulse(self.pulse_us)
        self.holding = True

    def move(self, delta_us: float) -> None:
        self.goto(self.pulse_us + (-delta_us if self.invert else delta_us))

    def hold(self) -> None:
        self.goto(self.pulse_us)

    def release(self) -> None:
        """Stop sending pulses: the servo goes limp and stops humming."""
        self.output.release()
        self.holding = False
