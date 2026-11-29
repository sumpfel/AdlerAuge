"""Pan/tilt hardware of AdlerAuge on the Orange Pi Zero 3W.

    pan   28BYJ-48 stepper motor, through a ULN2003 driver on 4 GPIO pins
    tilt  SG90 micro servo on a hardware PWM pin

The Orange Pi does all the control itself: it generates the step sequence for the
stepper and the pulses for the servo. The ULN2003 only switches the coil current,
which a GPIO pin cannot deliver.

Wiring and power: doc/wiring.md
"""

from __future__ import annotations

import contextlib
import re
import threading
import time

# Physical header pin -> GPIO name on the Orange Pi Zero 3W (from `gpio readall`).
HEADER_PINS = {
    3: "PB3", 5: "PB2", 7: "PB4", 8: "PB9", 10: "PB10", 11: "PB0", 12: "PB5", 13: "PB1",
    15: "PE11", 16: "PL2", 18: "PL3", 19: "PE2", 21: "PE3", 22: "PD0", 23: "PE1",
    24: "PE0", 26: "PE4", 27: "PL5", 28: "PL4", 29: "PE12", 31: "PE13", 32: "PD1",
    33: "PD3", 35: "PB6", 36: "PD2", 37: "PD4", 38: "PB8", 40: "PB7",
}


def gpio_line(pin: int | str) -> tuple[str, str, int]:
    """Header pin number (e.g. 11) or GPIO name (e.g. "PB0") -> (name, chip device, line)."""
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


# ------------------------------------------------------------------------------ outputs


class GpioPin:
    """One GPIO output via the GPIO character device."""

    def __init__(self, pin: int | str):
        from periphery import GPIO  # imported here so the dummy hardware works without it

        name, chip, line = gpio_line(pin)
        self.label = f"pin {pin} ({name})" if str(pin).isdigit() else name
        try:
            self._gpio = GPIO(chip, line, "low", label="adlerauge")
        except OSError as exc:
            raise OSError(exc.errno, f"GPIO {self.label}: {exc.strerror or exc}") from exc

    def write(self, value: bool) -> None:
        self._gpio.write(value)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._gpio.write(False)
        self._gpio.close()


class SysfsPwmOutput:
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
    """Stands in for a GPIO pin or PWM output when there is no hardware."""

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


# --------------------------------------------------------------------------------- axes


class Servo:
    """Servo on a PWM output, positioned by pulse width in microseconds."""

    def __init__(self, output, min_us: float, max_us: float, center_us: float,
                 invert: bool = False):
        self.output = output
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
        self.output.release()
        self.holding = False


# Coil patterns for ULN2003 inputs IN1..IN4.
HALF_STEP = ((1, 0, 0, 0), (1, 1, 0, 0), (0, 1, 0, 0), (0, 1, 1, 0),
             (0, 0, 1, 0), (0, 0, 1, 1), (0, 0, 0, 1), (1, 0, 0, 1))
FULL_STEP = ((1, 1, 0, 0), (0, 1, 1, 0), (0, 0, 1, 1), (1, 0, 0, 1))
COILS_OFF = (0, 0, 0, 0)


class Stepper:
    """28BYJ-48 through a ULN2003, driven from a background thread.

    Callers only set targets (goto / move); the thread steps there with a gentle
    speed ramp. The motor has no position sensor: angle 0 is where it was at start.
    The coils are switched off shortly after each move (the gearbox holds the
    position), which saves power and heat. Use hold=True to keep them powered.
    """

    START_SPS = 250       # steps/s the motor can start or reverse at without losing steps
    ACCEL = 1500.0        # steps/s per second
    RELEASE_AFTER = 0.3   # seconds standing still before the coils are switched off
    LEAD_TIME = 0.25      # a held key may run this far (in seconds) ahead of the motor

    def __init__(self, coils, *, half_step: bool = True, gear_ratio: float = 64.0,
                 max_speed_dps: float = 60.0, limit_deg: float = 180.0,
                 hold: bool = False, invert: bool = False):
        if len(coils) != 4:
            raise ValueError("the stepper needs exactly 4 coil outputs (IN1..IN4)")
        self.coils = coils
        self.half_step = half_step
        self.steps_per_rev = (64 if half_step else 32) * gear_ratio
        self.max_speed_dps = max_speed_dps
        self.limit_deg = limit_deg
        self.hold = hold
        self.invert = invert
        self.position = 0         # steps from the start position
        self.energized = False
        self.error: BaseException | None = None
        self._seq = HALF_STEP if half_step else FULL_STEP
        self._max_sps = max_speed_dps / 360 * self.steps_per_rev
        self._start_sps = min(self.START_SPS, self._max_sps)
        self._lead = max(1, round(self._max_sps * self.LEAD_TIME))
        self._phase = 0
        self._state = COILS_OFF
        self._target = 0
        self._goal = 0.0
        self._stop = False
        self._release_requested = False
        self._cond = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="stepper", daemon=True)
        self._thread.start()

    # -------------------------------------------------------------------- public API

    @property
    def angle(self) -> float:
        return self.position / self.steps_per_rev * 360

    @property
    def target_angle(self) -> float:
        return self._target / self.steps_per_rev * 360

    @property
    def moving(self) -> bool:
        return self._target != self.position

    def goto(self, angle_deg: float) -> None:
        with self._cond:
            self._set_target(angle_deg / 360 * self.steps_per_rev)

    def move(self, delta_deg: float) -> None:
        """Move relative to the current target, e.g. once per key press."""
        delta = delta_deg / 360 * self.steps_per_rev
        with self._cond:
            # Keep the target close to the motor: when a held key is released, the
            # motor stops right away instead of working off a long backlog.
            lead = max(abs(delta), self._lead)
            target = min(self.position + lead, max(self.position - lead, self._goal + delta))
            self._set_target(target)

    def release(self) -> None:
        """Stop where the motor is and switch the coils off."""
        with self._cond:
            self._target = self._goal = self.position
            self._release_requested = True
            self._cond.notify()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the motor has reached its target. Returns False on timeout."""
        end = None if timeout is None else time.monotonic() + timeout
        while self.moving and self._thread.is_alive():
            if end is not None and time.monotonic() > end:
                return False
            time.sleep(0.01)
        return not self.moving

    def close(self) -> None:
        """Stop the thread and switch the coils off. The coil pins stay open:
        whoever opened them closes them."""
        with self._cond:
            self._stop = True
            self._cond.notify()
        self._thread.join(timeout=2)

    # -------------------------------------------------------------------- internals

    def _set_target(self, steps: float) -> None:  # caller holds self._cond
        if self.limit_deg:
            limit = self.limit_deg / 360 * self.steps_per_rev
            steps = min(limit, max(-limit, steps))
        self._goal = steps            # unrounded, so repeated small moves add up exactly
        self._target = round(steps)   # whole steps for the motor
        self._cond.notify()

    def _write(self, state: tuple[int, int, int, int]) -> None:
        for coil, old, new in zip(self.coils, self._state, state):
            if old != new:
                coil.write(bool(new))
        self._state = state
        self.energized = state != COILS_OFF

    def _run(self) -> None:
        try:
            self._loop()
        except BaseException as exc:  # e.g. a GPIO error: the UI thread reports it
            self.error = exc
        finally:
            with contextlib.suppress(Exception):
                self._write(COILS_OFF)

    def _wait_for_target(self, idle_since: float) -> int | None:
        """Sleep until there is somewhere to go. Returns the remaining steps, None = stop."""
        with self._cond:
            while True:
                if self._stop:
                    return None
                if self._release_requested:
                    self._release_requested = False
                    self._write(COILS_OFF)
                if self._target != self.position:
                    return self._target - self.position
                if self.energized and not self.hold:
                    wait = idle_since + self.RELEASE_AFTER - time.perf_counter()
                    if wait <= 0:
                        self._write(COILS_OFF)
                        continue
                    self._cond.wait(wait)
                else:
                    self._cond.wait()

    def _loop(self) -> None:
        speed = 0.0       # steps/s, 0 = standing still
        direction = 0
        next_step = 0.0
        idle_since = time.perf_counter()
        while True:
            remaining = self._wait_for_target(idle_since)
            if remaining is None:
                return
            now = time.perf_counter()
            step_dir = 1 if remaining > 0 else -1
            if speed == 0.0 or step_dir != direction or now - next_step > 0.05:
                # start (or reverse, or catch up after a stall of the program) at start speed
                speed, direction, next_step = self._start_sps, step_dir, now
            else:
                stopping = (speed ** 2 - self._start_sps ** 2) / (2 * self.ACCEL)
                if abs(remaining) <= stopping:
                    speed = max(self._start_sps, speed - self.ACCEL / speed)
                else:
                    speed = min(self._max_sps, speed + self.ACCEL / speed)
            delay = next_step - now
            if delay > 0:
                time.sleep(delay)
            with self._cond:
                if (self._target - self.position) * direction <= 0:
                    continue  # the target changed while we waited: decide again
                phase_dir = -direction if self.invert else direction
                self._phase = (self._phase + phase_dir) % len(self._seq)
                self._write(self._seq[self._phase])
                self.position += direction
                if self._target == self.position:
                    speed = 0.0
            next_step += 1 / speed if speed else 0
            idle_since = time.perf_counter()
