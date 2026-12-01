"""Hardware PWM outputs of the Orange Pi Zero 3W (e.g. header pin 7 = pwmchip0 channel 0)."""

import contextlib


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
