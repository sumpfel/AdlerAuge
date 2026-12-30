#!/usr/bin/env python3
"""Keep turning the figure to the nearest person. Ctrl+C stops it.

The radars turn with the figure and see false movement while it turns. So it looks, turns,
waits a moment, and looks again. Needs the radar website (radar_web.py) running.

Examples:
    sudo .venv/bin/python src/follow_person.py
    sudo .venv/bin/python src/follow_person.py --limit 180   # never wind the cables up further
    .venv/bin/python src/follow_person.py --dummy            # only say what it would do
"""

import argparse
import contextlib
import errno
import math
import signal
import statistics
import sys
import time

from motors import Stepper
from pins import DummyPin, GpioPin
from radar import STATE_URL, get_state

STEPPER_PINS = ("11", "32", "13", "15")  # IN1..IN4
GEAR_RATIO = 64 * 28 / 35  # motor gearbox, then motor gear 35 : centre gear 28
LOOK_S = 0.6               # collect targets this long before turning
SAME_PERSON_DEG = 25


def nearest_person(states: list[dict], min_distance: float) -> tuple[float, float] | None:
    """(angle, distance) of the nearest person, None if most of the states do not agree on one."""
    seen = []
    for state in states:
        near = [t for t in state["targets"] if t["distance"] >= min_distance]
        if near:
            seen.append(min(near, key=lambda t: t["distance"]))
    if not states or len(seen) <= len(states) / 2:
        return None
    seen.sort(key=lambda t: t["distance"])
    middle = seen[len(seen) // 2]  # not fooled by a target that shows up only briefly
    offsets = [o for t in seen if abs(o := wrap(t["angle"] - middle["angle"])) <= SAME_PERSON_DEG]
    if len(offsets) <= len(states) / 2:
        return None
    return wrap(middle["angle"] + statistics.mean(offsets)), middle["distance"]


def wrap(angle: float) -> float:
    """The same direction as -180..180 degrees."""
    return (angle + 180) % 360 - 180


def choose_turn(turn: float, position: float, limit: float) -> float:
    """The shorter way round, or the longer one if the shorter would go past the limit."""
    ways = sorted((turn, turn - math.copysign(360, turn)), key=abs)
    for way in ways:
        if not limit or abs(position + way) <= limit:
            return way
    return 0.0


def look(args: argparse.Namespace) -> list[dict]:
    states = []
    end = time.monotonic() + LOOK_S
    while time.monotonic() < end:
        states.append(get_state(args.url))
        time.sleep(0.1)
    return states


def follow(stepper: Stepper, args: argparse.Namespace) -> None:
    said = None

    def say(text: str) -> None:
        nonlocal said
        if text != said:
            print(text, flush=True)
            said = text

    while True:
        try:
            states = look(args)
        except (OSError, ValueError) as exc:
            say(f"waiting for the radar website: {exc}")
            time.sleep(1)
            continue
        if states[-1]["error"]:
            say(f"waiting for the radars: {states[-1]['error']}")
            continue
        person = nearest_person(states, args.min_distance)
        if person is None:
            say("nobody there for sure")
            continue
        angle, distance = person
        if abs(angle) <= args.tolerance:
            say("looking at the nearest person")
            continue
        # The stepper counts to the left, the radars to the right.
        turn = choose_turn(-angle, stepper.angle, args.limit)
        if not turn:
            say("the nearest person is past the limit")
            continue
        say(f"person at {distance:.1f} m: turning {abs(turn):.0f}° {'left' if turn > 0 else 'right'}")
        stepper.goto(stepper.angle + turn)
        stepper.wait()
        if stepper.error is not None:
            raise stepper.error
        time.sleep(args.settle)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dummy", action="store_true", help="do not move the motor")
    p.add_argument("--speed", type=float, default=60, help="degrees per second (default 60)")
    p.add_argument("--tolerance", type=float, default=12,
                   help="do not turn for less than this many degrees (default 12)")
    p.add_argument("--settle", type=float, default=1.0,
                   help="seconds to wait after a turn before looking again (default 1)")
    p.add_argument("--min-distance", type=float, default=0.3,
                   help="ignore targets nearer than this, in metres (default 0.3)")
    p.add_argument("--limit", type=float, default=0,
                   help="turn at most this far from the start position, both ways (default 0 = no limit)")
    p.add_argument("--gear-ratio", type=float, default=GEAR_RATIO,
                   help=f"motor turns per turn of the figure (default {GEAR_RATIO:g})")
    p.add_argument("--url", default=STATE_URL, help=argparse.SUPPRESS)
    args = p.parse_args()
    if not 1 <= args.speed <= 100:
        p.error("--speed must be 1-100")
    if args.limit and args.limit < 180:
        p.error("--limit must be 0 or at least 180, or some directions cannot be reached")
    return args


def main() -> int:
    args = parse_args()
    for sig in (signal.SIGTERM, signal.SIGHUP):  # release the motor on kill, too
        signal.signal(sig, lambda *_: sys.exit(1))
    with contextlib.ExitStack() as stack:
        try:
            coils = []
            for pin in STEPPER_PINS:
                coil = DummyPin(pin) if args.dummy else GpioPin(pin)
                stack.callback(coil.close)
                coils.append(coil)
            stepper = Stepper(coils, gear_ratio=args.gear_ratio, max_speed_dps=args.speed,
                              limit_deg=args.limit)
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
