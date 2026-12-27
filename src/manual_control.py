#!/usr/bin/env python3
"""Turn and tilt the AdlerAuge camera with the keyboard, and show the weather.

    pan      28BYJ-48 stepper via ULN2003 on header pins 11, 32, 13, 15 (IN1..IN4)
    tilt     SG90 servo on header pin 7 (hardware PWM, pwmchip0 channel 0)
    weather  DHT11 temperature and humidity sensor on header pin 22

Runs in any terminal, also over SSH. Keys:

    Left/Right  or  A/D    start turning that way (stepper), no need to hold the key
    Space                  stop turning
    + / -                  turn faster / slower
    Up/Down     or  W/S    tilt (servo)
    . / ,                  bigger / smaller tilt steps
    C                      back to the start position / tilt center
    R                      release both motors / hold the servo again
    Q or Esc               quit (motors are released)

The stepper has no position sensor: wherever it stands at start is 0 degrees.
It turns without end; C turns all the way back, also over several turns.

Examples:
    sudo .venv/bin/python src/manual_control.py
    sudo .venv/bin/python src/manual_control.py --pan-speed 30 --pan-limit 90
    .venv/bin/python src/manual_control.py --dummy        # no hardware, e.g. on a PC

Wiring and power: doc/wiring.md
"""

import argparse
import contextlib
import curses
import errno
import os
import signal
import sys
import time
from dataclasses import dataclass

from motors import Servo, Stepper
from pins import DummyPin, GpioPin, PwmOutput, gpio_line
from weather import DHT11, DummyDHT11, Reading, SensorError

PAN_SPEEDS = (1, 2, 5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90)  # deg/s, for + and -
TILT_STEPS = (5, 10, 20, 50, 100)  # microseconds per key press
DEFAULT_TILT_STEP = 2
BAR_WIDTH = 31
WEATHER_EVERY_S = 3.0    # how often to read the sensor
WEATHER_STALE_S = 10.0   # show why readings fail once the last good one is this old


@dataclass
class Hardware:
    stepper: Stepper
    tilt: Servo
    sensor: DHT11 | DummyDHT11 | None  # None = no sensor


def open_hardware(args: argparse.Namespace, stack: contextlib.ExitStack) -> Hardware:
    """Open motors and sensor; the stack closes them again on exit."""
    if args.dummy:
        coils = [DummyPin(f"IN{i}") for i in range(1, 5)]
        tilt_out = DummyPin("PWM")
    else:
        coils = []
        for pin in args.stepper_pins:
            coil = GpioPin(pin)
            stack.callback(coil.close)  # freed even if a later pin fails
            coils.append(coil)
        tilt_out = PwmOutput(args.tilt_chip, args.tilt_channel, args.freq)
        stack.callback(tilt_out.close)

    sensor = None
    if args.dummy and not args.no_sensor:
        sensor = DummyDHT11()
    elif not args.no_sensor:
        sensor = DHT11(args.sensor_pin)
        stack.callback(sensor.close)

    stepper = Stepper(coils, half_step=not args.full_step, gear_ratio=args.gear_ratio,
                      max_speed_dps=args.pan_speed, limit_deg=args.pan_limit,
                      hold=args.pan_hold, invert=args.invert_pan)
    stack.callback(stepper.close)  # registered last, so it runs before the pins are closed
    tilt = Servo(tilt_out, args.tilt_min_us, args.tilt_max_us, args.tilt_center_us,
                 args.invert_tilt)
    return Hardware(stepper, tilt, sensor)


# ---------------------------------------------------------------------------------- UI


def put(scr, y: int, x: int, text: str, attr: int = 0) -> None:
    """addstr that does not crash when the terminal is too small."""
    with contextlib.suppress(curses.error):
        scr.addstr(y, x, text, attr)


def bar(fraction: float) -> str:
    pos = round(min(1.0, max(0.0, fraction)) * (BAR_WIDTH - 1))
    return "-" * pos + "O" + "-" * (BAR_WIDTH - 1 - pos)


class ControlScreen:
    """The terminal screen: reads keys, moves the motors, shows motors and weather."""

    def __init__(self, scr, hw: Hardware, title: str):
        self.scr = scr
        self.stepper = hw.stepper
        self.tilt = hw.tilt
        self.sensor = hw.sensor
        self.title = title
        self.tilt_step = DEFAULT_TILT_STEP  # index into TILT_STEPS
        self.weather: Reading | None = None   # last good reading
        self.weather_error: str | None = None  # why the last reading failed
        self.next_weather = 0.0

    def run(self) -> None:
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
        self.scr.keypad(True)
        self.scr.timeout(50)  # redraw while the stepper moves, even without key presses
        while True:
            if self.stepper.error is not None:
                raise self.stepper.error
            self.update_weather()
            self.draw()
            if not self.handle_key(self.scr.getch()):
                return

    def handle_key(self, key: int) -> bool:
        """React to one key (-1 = none). Returns False to quit."""
        tilt_us = TILT_STEPS[self.tilt_step]
        if key in (curses.KEY_LEFT, ord("a"), ord("A")):
            self.stepper.run(-1)
        elif key in (curses.KEY_RIGHT, ord("d"), ord("D")):
            self.stepper.run(1)
        elif key in (curses.KEY_UP, ord("w"), ord("W")):
            self.tilt.move(tilt_us)
        elif key in (curses.KEY_DOWN, ord("s"), ord("S")):
            self.tilt.move(-tilt_us)
        elif key in (ord("+"), ord("=")):
            faster = [v for v in PAN_SPEEDS if v > self.stepper.max_speed_dps]
            if faster:
                self.stepper.set_speed(faster[0])
        elif key in (ord("-"), ord("_")):
            slower = [v for v in PAN_SPEEDS if v < self.stepper.max_speed_dps]
            if slower:
                self.stepper.set_speed(slower[-1])
        elif key == ord("."):
            self.tilt_step = min(self.tilt_step + 1, len(TILT_STEPS) - 1)
        elif key == ord(","):
            self.tilt_step = max(self.tilt_step - 1, 0)
        elif key in (ord("c"), ord("C")):
            self.stepper.goto(0)
            self.tilt.goto(self.tilt.center_us)
        elif key == ord(" "):
            self.stepper.stop()
        elif key in (ord("r"), ord("R")):
            if self.tilt.holding or self.stepper.energized or self.stepper.moving:
                self.stepper.release()
                self.tilt.release()
            else:
                self.tilt.hold()
        elif key in (ord("q"), ord("Q"), 27):  # 27 = Esc
            return False
        return True

    def update_weather(self) -> None:
        """Read the sensor every few seconds, but only while the stepper stands still:
        a reading keeps Python busy for ~26 ms, which would make the stepper stutter."""
        now = time.monotonic()
        if self.sensor is None or now < self.next_weather or self.stepper.moving:
            return
        self.next_weather = now + WEATHER_EVERY_S
        try:
            self.weather = self.sensor.read()
            self.weather_error = None
        except SensorError as exc:
            self.weather_error = str(exc)

    def weather_text(self) -> str:
        if self.sensor is None:
            return "off"
        if self.weather is None:
            return "no reading yet"
        age = time.monotonic() - self.weather.time
        return (f"{self.weather.temperature_c:.1f} C   {self.weather.humidity_pct:.0f} % humidity"
                f"   ({age:.0f} s ago)")

    def weather_problem(self) -> str | None:
        """Why readings fail, once it matters: a single failed reading is normal."""
        if self.weather_error is None:
            return None
        if self.weather is not None and time.monotonic() - self.weather.time < WEATHER_STALE_S:
            return None
        return f"{self.sensor.label}: {self.weather_error}"

    def draw(self) -> None:
        stepper, tilt, scr = self.stepper, self.tilt, self.scr
        limit = stepper.limit_deg or 180
        shown = stepper.angle if stepper.limit_deg else (stepper.angle + 180) % 360 - 180
        if stepper.moving:
            pan_state = "moving"
        else:
            pan_state = "coils on" if stepper.energized else "coils off"
        tilt_state = "holding" if tilt.holding else "released"
        tilt_pos = (tilt.pulse_us - tilt.min_us) / (tilt.max_us - tilt.min_us)

        scr.erase()
        put(scr, 0, 0, self.title, curses.A_BOLD)
        put(scr, 2, 0, f"pan     {-limit:+5.0f} [{bar((shown + limit) / (2 * limit))}] {limit:+4.0f}"
                       f"  {stepper.angle:+7.1f} deg  {pan_state}")
        put(scr, 3, 0, f"tilt    {tilt.min_us:5.0f} [{bar(tilt_pos)}] {tilt.max_us:4.0f}"
                       f"  {tilt.pulse_us:5.0f} us   {tilt_state}")
        put(scr, 4, 0, f"weather {self.weather_text()}")
        put(scr, 5, 8, self.weather_problem() or "")
        put(scr, 6, 0, f"pan speed: {stepper.max_speed_dps:g} deg/s,"
                       f" {'half' if stepper.half_step else 'full'} steps"
                       f"     tilt step: {TILT_STEPS[self.tilt_step]} us")
        put(scr, 8, 0, "Left/Right or A/D: start turning   Space: stop   +/-: speed", curses.A_DIM)
        put(scr, 9, 0, "Up/Down or W/S: tilt   ,/.: tilt step", curses.A_DIM)
        put(scr, 10, 0, "C: center   R: release/hold   Q: quit", curses.A_DIM)
        scr.refresh()


# -------------------------------------------------------------------------------- main


def gpio_pin(text: str) -> str:
    """argparse type: one header pin or GPIO name."""
    try:
        gpio_line(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return text


def pin_list(text: str) -> list[str]:
    pins = [gpio_pin(p.strip()) for p in text.split(",") if p.strip()]
    if len(pins) != 4:
        raise argparse.ArgumentTypeError("need 4 pins for IN1,IN2,IN3,IN4, e.g. 11,32,13,15")
    return pins


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Turn (stepper) and tilt (servo) the camera with the keyboard, show the weather.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--dummy", action="store_true", help="no hardware, to try the controls anywhere")
    g = p.add_argument_group("pan: 28BYJ-48 stepper")
    g.add_argument("--stepper-pins", type=pin_list, default="11,32,13,15", metavar="IN1,IN2,IN3,IN4",
                   help="header pins (or GPIO names like PB0) wired to the ULN2003 inputs")
    g.add_argument("--pan-speed", type=float, default=60.0,
                   help="speed at start in degrees per second (+/- changes it)")
    g.add_argument("--pan-limit", type=float, default=0.0,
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
    g = p.add_argument_group("weather: DHT11 sensor")
    g.add_argument("--sensor-pin", type=gpio_pin, default="22",
                   help="header pin (or GPIO name) wired to the sensor's DATA")
    g.add_argument("--no-sensor", action="store_true", help="run without the sensor")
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
    stepper_gpios = {gpio_line(pin)[0] for pin in args.stepper_pins}
    if len(stepper_gpios) != 4:
        p.error("--stepper-pins must be 4 different pins")
    if not args.no_sensor and gpio_line(args.sensor_pin)[0] in stepper_gpios:
        p.error("--sensor-pin is already one of the --stepper-pins")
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
            hw = open_hardware(args, stack)
            hw.tilt.hold()  # move to center
        except (OSError, LookupError, TimeoutError, ImportError, ValueError) as exc:
            print(f"error: cannot start: {explain_error(args, exc)}", file=sys.stderr)
            return 1

        title = "AdlerAuge pan/tilt" + (" - DUMMY, no hardware" if args.dummy else "")
        try:
            curses.wrapper(lambda scr: ControlScreen(scr, hw, title).run())
        except KeyboardInterrupt:  # Ctrl+C
            pass
        except OSError as exc:
            print(f"error: {explain_error(args, exc)}", file=sys.stderr)
            return 1
    print("Motors released.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
