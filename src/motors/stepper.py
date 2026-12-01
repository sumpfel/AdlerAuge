"""Pan: 28BYJ-48 stepper motor through a ULN2003 driver on 4 GPIO pins.

The Orange Pi generates the step sequence itself. The ULN2003 only switches the coil
current, which a GPIO pin cannot deliver.
"""

import contextlib
import threading
import time

# Coil patterns for the ULN2003 inputs IN1..IN4.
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
        self.coils = coils        # 4 pins.GpioPin, opened and closed by the caller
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
