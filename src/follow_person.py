#!/usr/bin/env python3
"""Keep turning the figure to a person. Ctrl+C stops it.

Whoever the front radar sees is followed, even if somebody else is nearer. With nobody in
front it turns to the nearest person. Then it stays locked on that person, turning smoothly
along, until the radars lose them. Needs the radar website (radar_web.py) running.

Examples:
    sudo .venv/bin/python src/follow_person.py
    .venv/bin/python src/follow_person.py --dummy   # only say what it would do
"""

import argparse
import contextlib
import errno
import math
import signal
import statistics
import sys
import time
from collections import deque

from motors import Stepper
from pins import DummyPin, GpioPin
from radar import STATE_URL, get_state

STEPPER_PINS = ("11", "32", "13", "15")  # IN1..IN4
GEAR_RATIO = 64 * 28 / 35  # motor gearbox, then motor gear 35 : centre gear 28
PERIOD_S = 0.05
LOOK_S = 0.6               # collect targets this long before choosing a person
LOST_S = 1.5               # not seen for this long: choose again
AWAY_S = 6.0               # not in front after turning this long: choose again
GAIN = 2.0                 # degrees per second for each degree off
START_DEG, STOP_DEG = 6.0, 1.5  # standing still ends / begins at this many degrees off
WALK_DPS, STAND_DPS = 8.0, 3.0  # a person counts as walking / standing again at this speed
MAX_WALK_DPS = 45.0        # nobody walks around the figure faster
SAME_PERSON_DEG = 25


def find_person(states: list[dict], min_distance: float) -> tuple[float, float] | None:
    """(angle, distance) of the person to turn to, None if there is none for sure."""
    front, everywhere = [], []
    for state in states:
        targets = [t for t in state["targets"] if t["distance"] >= min_distance]
        everywhere.append(min(targets, key=lambda t: t["distance"], default=None))
        # The followed person is about straight ahead: stay with them if others come in.
        ahead = [t for t in targets if t["sensor"] == "front"]
        front.append(min(ahead, key=lambda t: abs(t["angle"]), default=None))
    return agree(front) or agree(everywhere)


def agree(found: list[dict | None]) -> tuple[float, float] | None:
    """(angle, distance) if most of the targets are the same person, else None."""
    seen = sorted((t for t in found if t), key=lambda t: t["distance"])
    if not seen:
        return None
    middle = seen[len(seen) // 2]  # not fooled by a target that shows up only briefly
    offsets = [o for t in seen if abs(o := wrap(t["angle"] - middle["angle"])) <= SAME_PERSON_DEG]
    if len(offsets) <= len(found) / 2:
        return None
    return wrap(middle["angle"] + statistics.mean(offsets)), middle["distance"]


def wrap(angle: float) -> float:
    """The same direction as -180..180 degrees."""
    return (angle + 180) % 360 - 180


class Person:
    """The followed person: direction in the room (degrees, counted like the stepper), its
    speed, and distance. Smoothed, and carried on for a moment when the radars miss them."""

    def __init__(self, direction: float, distance: float, now: float):
        self.direction = direction
        self.distance = distance
        self.speed = 0.0
        self.time = self.seen = self.in_front = now

    def predict(self, now: float) -> None:
        dt, self.time = now - self.time, now
        if now - self.seen > 0.4:
            self.speed *= max(0.0, 1 - 4 * dt)  # do not run away from the last known place
        self.direction += self.speed * dt

    def offset(self, direction: float, distance: float) -> float | None:
        """How far a target is from where the person should be, None if it is not them."""
        off = wrap(direction - self.direction)
        reach = max(20.0, math.degrees(0.6 / max(distance, 0.6)))  # one step to the side
        return off if abs(off) <= reach and abs(distance - self.distance) <= 0.8 else None

    def update(self, off: float, distance: float, dt: float, now: float) -> None:
        self.direction += 0.35 * off
        self.speed = min(MAX_WALK_DPS, max(-MAX_WALK_DPS, self.speed + 0.06 * off / dt))
        self.distance += 0.35 * (distance - self.distance)
        self.seen = now


class Follower:
    def __init__(self, stepper: Stepper, args: argparse.Namespace):
        self.stepper = stepper
        self.args = args
        self.person: Person | None = None
        self.turning = False
        self.looks: list[tuple[float, dict]] = []       # recent states, to choose a person
        self.headings = deque(maxlen=60)                # (time, angle) of the figure
        self.frames: dict[str, float] = {}              # time of the last frame per sensor
        self.said = None

    def say(self, text: str) -> None:
        if text != self.said:
            print(text, flush=True)
            self.said = text

    def heading_at(self, when: float) -> float:
        """Where the figure looked at that time."""
        later = None
        for t, angle in reversed(self.headings):
            if t <= when:
                if later is None or later[0] == t:
                    return angle
                return angle + (later[1] - angle) * (when - t) / (later[0] - t)
            later = t, angle
        return self.headings[0][1]

    def step(self, state: dict, now: float) -> None:
        """One round: take in what the radars see, then set the motor."""
        self.headings.append((now, self.stepper.angle))
        targets = [t for t in state["targets"] if t["distance"] >= self.args.min_distance]
        if self.person is None:
            self.choose({"targets": targets}, now)
        else:
            self.track(targets, now)
        self.drive(now)

    def choose(self, state: dict, now: float) -> None:
        if self.stepper.moving:  # the radars see false movement while turning
            self.looks.clear()
            return
        self.looks.append((now, state))
        if now - self.looks[0][0] < LOOK_S:
            return
        found = find_person([s for _, s in self.looks], self.args.min_distance)
        self.looks.pop(0)
        if found is None:
            self.say("nobody there for sure")
            return
        angle, distance = found
        # The stepper counts to the left, the radars to the right.
        self.person = Person(self.stepper.angle - angle, distance, now)
        self.looks.clear()
        self.say(f"following a person at {distance:.1f} m, {abs(angle):.0f}° {'right' if angle > 0 else 'left'}")

    def track(self, targets: list[dict], now: float) -> None:
        person = self.person
        person.predict(now)
        for sensor in {t["sensor"] for t in targets}:
            mine = [t for t in targets if t["sensor"] == sensor]
            frame = now - mine[0]["age"]
            dt = frame - self.frames.get(sensor, 0)
            if dt < 0.03:
                continue  # the same frame as last time
            self.frames[sensor] = frame
            heading = self.heading_at(frame - self.args.lag)
            fits = [(abs(off), off, t["distance"]) for t in mine
                    if (off := person.offset(heading - t["angle"], t["distance"])) is not None]
            if fits:
                _, off, distance = min(fits)
                person.update(off, distance, min(max(dt, 0.08), 0.3), now)
        if abs(wrap(person.direction - self.stepper.angle)) < 60:
            person.in_front = now
        if now - person.seen > LOST_S or now - person.in_front > AWAY_S:
            self.person = None
            self.say("lost the person")

    def drive(self, now: float) -> None:
        person, stepper = self.person, self.stepper
        if person is None:
            if self.turning:
                stepper.stop()
                self.turning = False
            return
        off = wrap(person.direction - stepper.angle)
        walking = abs(person.speed) > (STAND_DPS if self.turning else WALK_DPS)
        self.turning = abs(off) > (STOP_DEG if self.turning else START_DEG) or walking
        if not self.turning:
            return  # the last goto() brings it to rest
        speed = GAIN * off + (person.speed if walking else 0)
        stepper.set_speed(min(self.args.speed, max(2.0, abs(speed))))
        # Aim ahead of a walking person, so the motor does not stop between two rounds.
        ahead = off + person.speed * 0.3
        if abs(speed) > 1:
            stepper.goto(stepper.angle + (ahead if ahead * speed > 0 else 0))


def follow(stepper: Stepper, args: argparse.Namespace) -> None:
    follower = Follower(stepper, args)
    while True:
        start = time.monotonic()
        if stepper.error is not None:
            raise stepper.error
        try:
            state = get_state(args.url)
        except (OSError, ValueError) as exc:
            state = {"error": f"radar website: {exc}", "targets": []}
        if state["error"]:
            follower.say(f"waiting for the {state['error']}")
        follower.step(state, time.monotonic())
        time.sleep(max(0.0, PERIOD_S - (time.monotonic() - start)))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dummy", action="store_true", help="do not move the motor")
    p.add_argument("--speed", type=float, default=60, help="degrees per second (default 60)")
    p.add_argument("--lag", type=float, default=0.3,
                   help="seconds the radars are behind (default 0.3): more if it swings past the\n"
                        "person, less if it hesitates")
    p.add_argument("--min-distance", type=float, default=0.4,
                   help="ignore targets nearer than this, in metres (default 0.4)")
    p.add_argument("--gear-ratio", type=float, default=GEAR_RATIO,
                   help=f"motor turns per turn of the figure (default {GEAR_RATIO:g})")
    p.add_argument("--url", default=STATE_URL, help=argparse.SUPPRESS)
    args = p.parse_args()
    if not 1 <= args.speed <= 100:
        p.error("--speed must be 1-100")
    return args


def main() -> int:
    args = parse_args()
    sys.setswitchinterval(0.0002)  # let the motor thread do its steps on time
    for sig in (signal.SIGTERM, signal.SIGHUP):  # release the motor on kill, too
        signal.signal(sig, lambda *_: sys.exit(1))
    with contextlib.ExitStack() as stack:
        try:
            coils = []
            for pin in STEPPER_PINS:
                coil = DummyPin(pin) if args.dummy else GpioPin(pin)
                stack.callback(coil.close)
                coils.append(coil)
            stepper = Stepper(coils, gear_ratio=args.gear_ratio, max_speed_dps=args.speed)
            stack.callback(stepper.close)
            follow(stepper, args)
        except KeyboardInterrupt:
            pass
        except (OSError, ImportError) as exc:
            hint = {errno.EBUSY: "the motor is used by another program (manual_control.py?)",
                    errno.EPERM: "start it with sudo", errno.EACCES: "start it with sudo",
                    }.get(getattr(exc, "errno", None), "")
            print(f"error: {exc}" + (f"\n  -> {hint}" if hint else ""), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
