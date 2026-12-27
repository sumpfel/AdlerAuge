"""Pan: 28BYJ-48 stepper motor through a ULN2003 driver on 4 GPIO pins.

The Orange Pi generates the step sequence itself. The ULN2003 only switches the coil
current, which a GPIO pin cannot deliver.
"""

import contextlib
import math
import threading
import time

# Coil patterns for the ULN2003 inputs IN1..IN4.
HALF_STEP = ((1, 0, 0, 0), (1, 1, 0, 0), (0, 1, 0, 0), (0, 1, 1, 0),
             (0, 0, 1, 0), (0, 0, 1, 1), (0, 0, 0, 1), (1, 0, 0, 1))
FULL_STEP = ((1, 1, 0, 0), (0, 1, 1, 0), (0, 0, 1, 1), (1, 0, 0, 1))
COILS_OFF = (0, 0, 0, 0)


class Stepper:
    """28BYJ-48 through a ULN2003, driven from a background thread.

    Callers say where to go: run() turns until stop(), goto() / move() turn to an
    angle. The thread does the steps with a gentle speed ramp, also when the speed
    or the direction changes. The motor has no position sensor: angle 0 is where it was at start.
    The coils are switched off shortly after each move (the gearbox holds the
    position), which saves power and heat. Use hold=True to keep them powered.
    """

    START_SPS = 250       # steps/s the motor can start or reverse at without losing steps
    ACCEL = 1500.0        # steps/s per second
    RELEASE_AFTER = 0.3   # seconds standing still before the coils are switched off
    LEAD_TIME = 0.25      # a held key may run this far (in seconds) ahead of the motor

    def __init__(self, coils, *, half_step: bool = True, gear_ratio: float = 64.0,
                 max_speed_dps: float = 60.0, limit_deg: float = 0.0,
                 hold: bool = False, invert: bool = False):
        if len(coils) != 4:
            raise ValueError("the stepper needs exactly 4 coil outputs (IN1..IN4)")
        self.coils = coils        # 4 pins.GpioPin, opened and closed by the caller
        self.half_step = half_step
        self.steps_per_rev = (64 if half_step else 32) * gear_ratio
        self.limit_deg = limit_deg  # 0 = turns without end
        self.hold = hold
        self.invert = invert
        self.position = 0         # steps from the start position
        self.energized = False
        self.error: BaseException | None = None
        self._seq = HALF_STEP if half_step else FULL_STEP
        self._speed = 0.0         # steps/s right now, 0 = standing still
        self._direction = 0       # +1 / -1: which way the motor is turning
        self._phase = 0
        self._state = COILS_OFF
        self._target: float = 0   # whole steps, or +-inf while turning without end
        self._goal = 0.0
        self._stop = False
        self._release_requested = False
        self._cond = threading.Condition()
        self.set_speed(max_speed_dps)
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
        return self._target != self.position or self._speed > 0

    def set_speed(self, speed_dps: float) -> None:
        """Change the top speed (degrees per second), also while turning."""
        if speed_dps <= 0:
            raise ValueError("the speed must be positive")
        with self._cond:
            self.max_speed_dps = speed_dps
            self._max_sps = speed_dps / 360 * self.steps_per_rev
            self._lead = max(1, round(self._max_sps * self.LEAD_TIME))

    def run(self, direction: int) -> None:
        """Keep turning (direction > 0: plus, < 0: minus) until stop() or the limit."""
        with self._cond:
            limit = self.limit_deg / 360 * self.steps_per_rev if self.limit_deg else math.inf
            self._goal = math.copysign(limit, direction)
            self._target = self._goal if math.isinf(limit) else round(self._goal)
            self._cond.notify()

    def stop(self) -> None:
        """Slow down and stand still."""
        with self._cond:
            steps = math.ceil(self._braking_steps()) if self._speed else 0
            self._set_target(self.position + self._direction * steps)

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
        """Stop at once, without slowing down, and switch the coils off."""
        with self._cond:
            self._target = self._goal = self.position
            self._speed = 0.0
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

    def _braking_steps(self) -> float:
        """Steps needed to slow down to a speed the motor can stop or reverse at."""
        return max(0.0, (self._speed ** 2 - self.START_SPS ** 2) / (2 * self.ACCEL))

    def _ramp(self, goal: float) -> float:
        """Speed for the next step, one step of acceleration closer to goal."""
        if self._speed > goal:
            return max(goal, math.sqrt(max(0.0, self._speed ** 2 - 2 * self.ACCEL)))
        return min(goal, math.sqrt(self._speed ** 2 + 2 * self.ACCEL))

    def _can_stop(self) -> bool:
        return self._speed <= self.START_SPS * 1.1  # the ramp may end a little above START_SPS

    def _wait_for_target(self, idle_since: float) -> float | None:
        """Sleep until there is something to do. Returns the remaining steps, None = stop.
        Caller holds self._cond."""
        while True:
            if self._stop:
                return None
            if self._release_requested:
                self._release_requested = False
                self._write(COILS_OFF)
            if self._target != self.position or self._speed:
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
        next_step = 0.0
        idle_since = time.perf_counter()
        while True:
            with self._cond:
                remaining = self._wait_for_target(idle_since)
                if remaining is None:
                    return
                now = time.perf_counter()
                if self._speed and now - next_step > 0.05:
                    self._speed = 0.0  # the program stalled, so the motor stands still
                ahead = remaining * self._direction  # < 0: the target is behind us
                if self._speed and ahead <= 0 and not self._can_stop():
                    self._speed = self._ramp(self.START_SPS)  # slow down before turning back
                elif self._speed == 0 or ahead <= 0:
                    if remaining == 0:
                        self._speed = 0.0
                        continue
                    if self._speed == 0:
                        next_step = now
                    self._direction = 1 if remaining > 0 else -1
                    self._speed = min(self.START_SPS, self._max_sps)
                elif ahead <= self._braking_steps():
                    self._speed = self._ramp(min(self.START_SPS, self._max_sps))
                else:
                    self._speed = self._ramp(self._max_sps)
            delay = next_step - now
            if delay > 0:
                time.sleep(delay)
            with self._cond:
                if self._speed == 0:
                    continue  # released while we waited
                if (self._target - self.position) * self._direction <= 0 and self._can_stop():
                    continue  # the target changed while we waited: decide again
                phase_dir = -self._direction if self.invert else self._direction
                self._phase = (self._phase + phase_dir) % len(self._seq)
                self._write(self._seq[self._phase])
                self.position += self._direction
                next_step += 1 / self._speed
                if self._target == self.position and self._can_stop():
                    self._speed = 0.0
                idle_since = time.perf_counter()
