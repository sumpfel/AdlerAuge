"""Stand-in for real pins, so everything also runs on a PC without hardware."""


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
