#!/usr/bin/env python3
"""Turn and tilt the AdlerAuge camera with the keyboard.

    pan   28BYJ-48 stepper via ULN2003 on header pins 11, 12, 13, 15 (IN1..IN4)
    tilt  SG90 servo on header pin 7 (hardware PWM, pwmchip0 channel 0)

Runs in any terminal, also over SSH. Keys:

    Left/Right  or  A/D    turn (stepper)
    Up/Down     or  W/S    tilt (servo)
    + / -                  bigger / smaller steps
    C                      back to the start position / tilt center
    Space                  release both motors / hold the servo again
    Q or Esc               quit (motors are released)

The stepper has no position sensor: wherever it stands at start is 0 degrees.

Examples:
    sudo .venv/bin/python src/manual_control.py
    sudo .venv/bin/python src/manual_control.py --pan-speed 30 --pan-limit 90
    .venv/bin/python src/manual_control.py --dummy        # no hardware, e.g. on a PC

Wiring and power: doc/wiring.md
"""

from __future__ import annotations

import argparse
import contextlib
import curses
import errno
import os
import signal
import sys

from pantilt import DummyPin, GpioPin, Servo, Stepper, SysfsPwmOutput, gpio_line

# (pan degrees, tilt microseconds) per key press
STEP_LEVELS = ((0.5, 5), (1, 10), (2, 20), (5, 50), (15, 100))
DEFAULT_LEVEL = 2
BAR_WIDTH = 31


def open_hardware(args: argparse.Namespace, stack: contextlib.ExitStack) -> tuple[Stepper, Servo]:
    """Open stepper and servo; the stack closes them again on exit."""
    if args.dummy:
        coils = [DummyPin(f"IN{i}") for i in range(1, 5)]
        tilt_out = DummyPin("PWM")
    else:
        coils = []
        for pin in args.stepper_pins:
            coil = GpioPin(pin)
            stack.callback(coil.close)  # freed even if a later pin fails
            coils.append(coil)
        tilt_out = SysfsPwmOutput(args.tilt_chip, args.tilt_channel, args.freq)
        stack.callback(tilt_out.close)

    stepper = Stepper(coils, half_step=not args.full_step, gear_ratio=args.gear_ratio,
                      max_speed_dps=args.pan_speed, limit_deg=args.pan_limit,
                      hold=args.pan_hold, invert=args.invert_pan)
    stack.callback(stepper.close)  # registered last, so it runs before the pins are closed
    tilt = Servo(tilt_out, args.tilt_min_us, args.tilt_max_us, args.tilt_center_us,
                 args.invert_tilt)
    return stepper, tilt


# ---------------------------------------------------------------------------------- UI


def put(scr, y: int, x: int, text: str, attr: int = 0) -> None:
    """addstr that does not crash when the terminal is too small."""
    with contextlib.suppress(curses.error):
        scr.addstr(y, x, text, attr)


def bar(fraction: float) -> str:
    pos = round(min(1.0, max(0.0, fraction)) * (BAR_WIDTH - 1))
    return "-" * pos + "O" + "-" * (BAR_WIDTH - 1 - pos)


def draw(scr, stepper: Stepper, tilt: Servo, level: int, title: str) -> None:
    pan_deg, tilt_us = STEP_LEVELS[level]
    limit = stepper.limit_deg or 180
    shown = stepper.angle if stepper.limit_deg else (stepper.angle + 180) % 360 - 180
    if stepper.moving:
        pan_state = "moving"
    else:
        pan_state = "coils on" if stepper.energized else "coils off"
    tilt_state = "holding" if tilt.holding else "released"

    scr.erase()
    put(scr, 0, 0, title, curses.A_BOLD)
    put(scr, 2, 0, f"pan  {-limit:+5.0f} [{bar((shown + limit) / (2 * limit))}] {limit:+4.0f}"
                   f"  {stepper.angle:+7.1f} deg  {pan_state}")
    put(scr, 3, 0, f"tilt {tilt.min_us:5.0f} [{bar((tilt.pulse_us - tilt.min_us) / (tilt.max_us - tilt.min_us))}]"
                   f" {tilt.max_us:4.0f}  {tilt.pulse_us:5.0f} us   {tilt_state}")
    put(scr, 5, 0, f"step: {pan_deg:g} deg / {tilt_us} us     pan max {stepper.max_speed_dps:g} deg/s,"
                   f" {'half' if stepper.half_step else 'full'} steps")
    put(scr, 7, 0, "Left/Right or A/D: turn       Up/Down or W/S: tilt", curses.A_DIM)
    put(scr, 8, 0, "+/-: step size   C: center   Space: release/hold   Q: quit", curses.A_DIM)
    scr.refresh()


def run_ui(scr, stepper: Stepper, tilt: Servo, title: str) -> None:
    with contextlib.suppress(curses.error):
        curses.curs_set(0)
    scr.keypad(True)
    scr.timeout(50)  # redraw while the stepper moves, even without key presses
    level = DEFAULT_LEVEL

    while True:
        if stepper.error is not None:
            raise stepper.error
        draw(scr, stepper, tilt, level, title)
        key = scr.getch()
        pan_deg, tilt_us = STEP_LEVELS[level]
        if key in (curses.KEY_LEFT, ord("a"), ord("A")):
            stepper.move(-pan_deg)
        elif key in (curses.KEY_RIGHT, ord("d"), ord("D")):
            stepper.move(pan_deg)
        elif key in (curses.KEY_UP, ord("w"), ord("W")):
            tilt.move(tilt_us)
        elif key in (curses.KEY_DOWN, ord("s"), ord("S")):
            tilt.move(-tilt_us)
        elif key in (ord("+"), ord("=")):
            level = min(level + 1, len(STEP_LEVELS) - 1)
        elif key in (ord("-"), ord("_")):
            level = max(level - 1, 0)
        elif key in (ord("c"), ord("C")):
            stepper.goto(0)
            tilt.goto(tilt.center_us)
        elif key == ord(" "):
            if tilt.holding or stepper.energized or stepper.moving:
                stepper.release()
                tilt.release()
            else:
                tilt.hold()
        elif key in (ord("q"), ord("Q"), 27):  # 27 = Esc
            return


# -------------------------------------------------------------------------------- main


def pin_list(text: str) -> list[str]:
    pins = [p.strip() for p in text.split(",") if p.strip()]
    if len(pins) != 4:
        raise argparse.ArgumentTypeError("need 4 pins for IN1,IN2,IN3,IN4, e.g. 11,12,13,15")
    for pin in pins:
        try:
            gpio_line(pin)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc
    return pins


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Turn (stepper) and tilt (servo) the camera with the keyboard.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--dummy", action="store_true", help="no hardware, to try the controls anywhere")
    g = p.add_argument_group("pan: 28BYJ-48 stepper")
    g.add_argument("--stepper-pins", type=pin_list, default="11,12,13,15", metavar="IN1,IN2,IN3,IN4",
                   help="header pins (or GPIO names like PB0) wired to the ULN2003 inputs")
    g.add_argument("--pan-speed", type=float, default=60.0, help="top speed in degrees per second")
    g.add_argument("--pan-limit", type=float, default=180.0,
                   help="turn at most this far from the start position, both ways (0 = no limit)")
    g.add_argument("--gear-ratio", type=float, default=64.0,
                   help="stepper gearbox ratio (many 28BYJ-48 are really 63.684)")
    g.add_argument("--full-step", action="store_true",
                   help="full steps: a bit more torque, but coarser (default: half steps)")
    g.add_argument("--pan-hold", action="store_true",
                   help="keep the coils powered when standing still (default: switch them off)")
    g.add_argument("--invert-pan", action="store_true", help="swap the turn direction")
    g = p.add_argument_group("tilt: SG90 servo")
    g.add_argument("--tilt-chip", type=int, default=0, help="N of /sys/class/pwm/pwmchipN")
    g.add_argument("--tilt-channel", type=int, default=0, help="PWM channel (0 = header pin 7)")
    g.add_argument("--tilt-min-us", type=float, default=1000.0, help="shortest allowed pulse")
    g.add_argument("--tilt-max-us", type=float, default=2000.0, help="longest allowed pulse")
    g.add_argument("--tilt-center-us", type=float, default=1500.0, help="center pulse")
    g.add_argument("--freq", type=float, default=50.0, help="servo pulse rate in Hz")
    g.add_argument("--invert-tilt", action="store_true", help="swap the tilt direction")
    args = p.parse_args(argv)

    if not 1 <= args.pan_speed <= 120:
        p.error("--pan-speed must be 1-120 degrees per second (the 28BYJ-48 tops out around 90)")
    if args.pan_limit < 0:
        p.error("--pan-limit must be 0 (no limit) or positive")
    if not 30 <= args.gear_ratio <= 100:
        p.error("--gear-ratio should be about 64")
    if not 20 <= args.freq <= 400:
        p.error("--freq must be between 20 and 400 Hz")
    if not 0 < args.tilt_min_us <= args.tilt_center_us <= args.tilt_max_us \
            or args.tilt_min_us == args.tilt_max_us:
        p.error("need 0 < --tilt-min-us <= --tilt-center-us <= --tilt-max-us")
    if args.tilt_max_us >= 1e6 / args.freq:
        p.error(f"--tilt-max-us must be shorter than the PWM period ({1e6 / args.freq:.0f} us)")
    if len({gpio_line(pin)[0] for pin in args.stepper_pins}) != 4:
        p.error("--stepper-pins must be 4 different pins")
    return args


def explain_error(args: argparse.Namespace, exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    if isinstance(exc, ImportError):
        return f"{exc}\n  -> run ./setup.sh and start the script with .venv/bin/python"
    if code in (errno.EACCES, errno.EPERM):
        return f"{exc}\n  -> permission denied, start it with sudo: sudo .venv/bin/python {sys.argv[0]}"
    if code == errno.EBUSY:
        return f"{exc}\n  -> that pin is already used by another program, driver or overlay"
    if "pwmchip" in str(exc) or isinstance(exc, LookupError):
        if isinstance(exc, LookupError) or code in (errno.EINVAL, errno.EIO, errno.ENODEV):
            return (f"{exc}\n  -> the PWM channel for the servo is not enabled: add"
                    f" 'pwm{args.tilt_channel}' to the overlays= line in /boot/orangepiEnv.txt"
                    " and reboot (see doc/wiring.md)")
    return str(exc)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    os.environ.setdefault("ESCDELAY", "25")  # react to Esc immediately
    # On kill or a dropped SSH session, still release the motors and free the pins.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(1))

    with contextlib.ExitStack() as stack:
        try:
            stepper, tilt = open_hardware(args, stack)
            tilt.hold()  # move to center
        except (OSError, LookupError, TimeoutError, ImportError, ValueError) as exc:
            print(f"error: cannot start: {explain_error(args, exc)}", file=sys.stderr)
            return 1

        title = "AdlerAuge pan/tilt" + (" - DUMMY, no hardware" if args.dummy else "")
        try:
            curses.wrapper(run_ui, stepper, tilt, title)
        except KeyboardInterrupt:  # Ctrl+C
            pass
        except OSError as exc:
            print(f"error: {explain_error(args, exc)}", file=sys.stderr)
            return 1
    print("Motors released.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
