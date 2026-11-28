#!/usr/bin/env python3
"""Move two servos (pan + tilt) with the keyboard.

Runs in any terminal, also over SSH. Keys:

    Left/Right  or  A/D    pan servo
    Up/Down     or  W/S    tilt servo
    + / -                  bigger / smaller step
    C                      center both servos
    Space                  release both servos (no signal, they go limp) / hold again
    Q or Esc               quit (servos are released)

Backends (--backend):
    pca9685   PCA9685 servo board on I2C, e.g. the Adafruit 16-channel servo HAT (default)
    sysfs     hardware PWM pins of the Orange Pi via /sys/class/pwm
    dummy     no hardware, to try the controls on a PC

Examples:
    .venv/bin/python src/servo_control.py                  # HAT on /dev/i2c-0, channels 0 (pan) and 1 (tilt)
    .venv/bin/python src/servo_control.py --list           # show I2C buses and PWM chips
    sudo .venv/bin/python src/servo_control.py --backend sysfs   # PWM pins 7 + 32 instead of the HAT
    .venv/bin/python src/servo_control.py --backend dummy

Wiring and power supply: see doc/servo-wiring.md
"""

from __future__ import annotations

import argparse
import contextlib
import curses
import errno
import glob
import os
import re
import signal
import sys
import time

STEPS_US = (1, 2, 5, 10, 20, 50, 100)
BAR_WIDTH = 31


# ----------------------------------------------------------------------------- outputs
# An output drives the signal wire of one servo:
#   set_pulse(us)  start or update the pulse
#   release()      stop the pulse, the servo goes limp
#   close()        stop the pulse and free the hardware


class SysfsPwmOutput:
    """One hardware PWM channel: /sys/class/pwm/pwmchip<chip>/pwm<channel>."""

    def __init__(self, chip: int, channel: int, freq_hz: float):
        from periphery import PWM  # imported here so the dummy backend works without it

        self.label = f"pwmchip{chip}/pwm{channel}"
        self._enabled = False
        with self._step("export"):
            self._pwm = PWM(chip, channel)
        try:
            with self._step("disable"):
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

    def _make_polarity_normal(self) -> None:
        # The Orange Pi Zero 3W driver starts channels as "inversed": that would turn a
        # 1.5 ms pulse into 18.5 ms, so refuse to run rather than drive the servo wrongly.
        try:
            polarity = self._pwm.polarity
        except OSError:
            return  # driver without polarity support: always normal
        if polarity != "normal":
            with self._step("set polarity to normal"):
                self._pwm.polarity = "normal"

    @contextlib.contextmanager
    def _step(self, what: str):
        """Add the channel and the failed step to sysfs errors."""
        try:
            yield
        except OSError as exc:
            raise OSError(exc.errno, f"{self.label}: {what} failed ({exc.strerror or exc})") from exc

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


class Pca9685:
    """PCA9685 16-channel PWM chip (the common 'PWM/servo driver' boards)."""

    MODE1, MODE2, PRESCALE, LED0_ON_L = 0x00, 0x01, 0xFE, 0x06
    OSC_HZ = 25_000_000  # internal oscillator

    def __init__(self, bus: int, address: int, freq_hz: float):
        from smbus2 import SMBus  # imported here so the other backends work without it

        self.address = address
        self._bus = SMBus(bus)
        prescale = min(255, max(3, round(self.OSC_HZ / (4096 * freq_hz)) - 1))
        self.period_us = 1e6 * 4096 * (prescale + 1) / self.OSC_HZ
        try:
            self._write(self.MODE1, 0x10)  # sleep, needed to change the prescaler
            self._write(self.PRESCALE, prescale)
            self._write(self.MODE2, 0x04)  # push-pull outputs
            self._write(self.MODE1, 0x20)  # wake up, register auto-increment
            time.sleep(0.001)              # oscillator start-up time
            self._write(self.MODE1, 0xA0)  # restart PWM
        except BaseException:
            self._bus.close()
            raise

    def _write(self, register: int, value: int) -> None:
        self._bus.write_byte_data(self.address, register, value)

    def set_pulse(self, channel: int, pulse_us: float) -> None:
        off = min(4095, round(pulse_us / self.period_us * 4096))
        self._set_channel(channel, [0, 0, off & 0xFF, off >> 8])

    def release(self, channel: int) -> None:
        self._set_channel(channel, [0, 0, 0, 0x10])  # "full off" bit

    def _set_channel(self, channel: int, data: list[int]) -> None:
        self._bus.write_i2c_block_data(self.address, self.LED0_ON_L + 4 * channel, data)

    def close(self) -> None:
        self._bus.close()


class Pca9685Output:
    def __init__(self, chip: Pca9685, channel: int):
        if not 0 <= channel <= 15:
            raise ValueError(f"PCA9685 channel must be 0-15, got {channel}")
        self._chip = chip
        self._channel = channel
        self.label = f"pca9685@{chip.address:#04x}/ch{channel}"

    def set_pulse(self, pulse_us: float) -> None:
        self._chip.set_pulse(self._channel, pulse_us)

    def release(self) -> None:
        self._chip.release(self._channel)

    def close(self) -> None:
        self.release()


class DummyOutput:
    """No hardware: lets you try the controls on any computer."""

    def __init__(self, channel: int):
        self.label = f"dummy/ch{channel}"

    def set_pulse(self, pulse_us: float) -> None:
        pass

    def release(self) -> None:
        pass

    def close(self) -> None:
        pass


def open_outputs(args: argparse.Namespace, stack: contextlib.ExitStack) -> list:
    """Open the pan and tilt outputs; the stack closes them again on exit."""
    if args.backend == "sysfs":
        def make(ch):
            return SysfsPwmOutput(args.chip, ch, args.freq)
    elif args.backend == "pca9685":
        chip = Pca9685(args.i2c_bus, args.i2c_addr, args.freq)
        stack.callback(chip.close)  # registered first, so it is closed last

        def make(ch):
            return Pca9685Output(chip, ch)
    else:
        make = DummyOutput

    outputs = []
    for ch in (args.pan, args.tilt):
        out = make(ch)
        stack.callback(out.close)  # if the 2nd channel fails, the 1st is still freed
        outputs.append(out)
    return outputs


# ------------------------------------------------------------------------------- servo


class Servo:
    def __init__(self, name: str, output, min_us: float, max_us: float,
                 center_us: float, invert: bool = False):
        self.name = name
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


# ---------------------------------------------------------------------------------- UI

HELP_LINES = (
    "Left/Right or A/D: pan        Up/Down or W/S: tilt",
    "+/-: step size   C: center   Space: release/hold   Q: quit",
)


def put(scr, y: int, x: int, text: str, attr: int = 0) -> None:
    """addstr that does not crash when the terminal is too small."""
    with contextlib.suppress(curses.error):
        scr.addstr(y, x, text, attr)


def draw(scr, servos: list[Servo], step_us: int, title: str) -> None:
    scr.erase()
    put(scr, 0, 0, title, curses.A_BOLD)
    for row, s in enumerate(servos, start=2):
        pos = round((s.pulse_us - s.min_us) / (s.max_us - s.min_us) * (BAR_WIDTH - 1))
        bar = "-" * pos + "O" + "-" * (BAR_WIDTH - 1 - pos)
        state = "holding " if s.holding else "released"
        put(scr, row, 0, f"{s.name:<4} [{bar}] {s.pulse_us:4.0f} us  {state}  {s.output.label}")
    s = servos[0]
    put(scr, 5, 0, f"step: {step_us} us    range {s.min_us:.0f}-{s.max_us:.0f} us,"
                   f" center {s.center_us:.0f} us")
    for row, line in enumerate(HELP_LINES, start=7):
        put(scr, row, 0, line, curses.A_DIM)
    scr.refresh()


def run_ui(scr, servos: list[Servo], title: str, step_us: int) -> None:
    with contextlib.suppress(curses.error):
        curses.curs_set(0)
    scr.keypad(True)
    steps = sorted(set(STEPS_US) | {step_us})
    step_i = steps.index(step_us)
    pan, tilt = servos

    while True:
        draw(scr, servos, steps[step_i], title)
        key = scr.getch()
        step = steps[step_i]
        if key in (curses.KEY_LEFT, ord("a"), ord("A")):
            pan.move(-step)
        elif key in (curses.KEY_RIGHT, ord("d"), ord("D")):
            pan.move(step)
        elif key in (curses.KEY_UP, ord("w"), ord("W")):
            tilt.move(step)
        elif key in (curses.KEY_DOWN, ord("s"), ord("S")):
            tilt.move(-step)
        elif key in (ord("+"), ord("=")):
            step_i = min(step_i + 1, len(steps) - 1)
        elif key in (ord("-"), ord("_")):
            step_i = max(step_i - 1, 0)
        elif key in (ord("c"), ord("C")):
            for s in servos:
                s.goto(s.center_us)
        elif key == ord(" "):
            if any(s.holding for s in servos):
                for s in servos:
                    s.release()
            else:
                for s in servos:
                    s.hold()
        elif key in (ord("q"), ord("Q"), 27):  # 27 = Esc
            return


# ------------------------------------------------------------------------- hardware list


def _natural_key(path: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path)]


def list_hardware() -> None:
    print("Hardware PWM controllers (for --backend sysfs):")
    chips = sorted(glob.glob("/sys/class/pwm/pwmchip*"), key=_natural_key)
    if not chips:
        print("  none found - hardware PWM is not enabled, see doc/servo-wiring.md")
    for path in chips:
        number = path.rsplit("pwmchip", 1)[1]
        try:
            with open(os.path.join(path, "npwm")) as f:
                npwm = int(f.read())
            channels = f"channels 0-{npwm - 1}"
        except (OSError, ValueError):
            channels = "channels ?"
        device = os.path.basename(os.path.realpath(os.path.join(path, "device")))
        exported = [os.path.basename(p) for p in glob.glob(os.path.join(path, "pwm[0-9]*"))]
        in_use = f"   exported: {', '.join(sorted(exported, key=_natural_key))}" if exported else ""
        print(f"  --chip {number:<4} {channels:<14} device {device}{in_use}")

    print("I2C buses (for --backend pca9685):")
    buses = sorted(glob.glob("/dev/i2c-*"), key=_natural_key)
    if not buses:
        print("  none found")
    for bus in buses:
        print(f"  --i2c-bus {bus.rsplit('-', 1)[1]:<4} {bus}")


# -------------------------------------------------------------------------------- main


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Move a pan and a tilt servo with the keyboard.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--list", action="store_true", help="list PWM chips and I2C buses, then exit")
    p.add_argument("--backend", choices=("pca9685", "sysfs", "dummy"), default="pca9685",
                   help="how the servo signal is generated")
    p.add_argument("--pan", type=int, default=0, metavar="CH", help="channel of the pan servo")
    p.add_argument("--tilt", type=int, default=1, metavar="CH", help="channel of the tilt servo")
    p.add_argument("--chip", type=int, default=0, help="sysfs: number N of /sys/class/pwm/pwmchipN")
    p.add_argument("--i2c-bus", type=int, default=0, help="pca9685: N of /dev/i2c-N")
    p.add_argument("--i2c-addr", type=lambda s: int(s, 0), default=0x40,
                   help="pca9685: I2C address")
    p.add_argument("--freq", type=float, default=50.0,
                   help="pulse rate in Hz (MEX 645MG: up to 330)")
    p.add_argument("--min-us", type=float, default=1020.0, help="shortest allowed pulse")
    p.add_argument("--max-us", type=float, default=2020.0, help="longest allowed pulse")
    p.add_argument("--center-us", type=float, default=1520.0,
                   help="center pulse (MEX 645MG neutral: 1520)")
    p.add_argument("--step", type=int, default=10, help="start step size in microseconds")
    p.add_argument("--invert-pan", action="store_true", help="swap the pan direction")
    p.add_argument("--invert-tilt", action="store_true", help="swap the tilt direction")
    args = p.parse_args(argv)

    period_us = 1e6 / args.freq if args.freq > 0 else 0
    if not 20 <= args.freq <= 400:
        p.error("--freq must be between 20 and 400 Hz")
    if not 0 < args.min_us <= args.center_us <= args.max_us or args.min_us == args.max_us:
        p.error("need 0 < --min-us <= --center-us <= --max-us and --min-us < --max-us")
    if args.max_us >= period_us:
        p.error(f"--max-us must be shorter than the PWM period ({period_us:.0f} us at {args.freq:g} Hz)")
    if args.step < 1:
        p.error("--step must be at least 1")
    if args.pan == args.tilt:
        p.error("--pan and --tilt must use different channels")
    return args


def explain_open_error(args: argparse.Namespace, exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    if isinstance(exc, ImportError):
        return f"{exc}\n  -> run ./setup.sh and start the script with .venv/bin/python"
    if code in (errno.EACCES, errno.EPERM):
        if args.backend == "pca9685":
            return (f"{exc}\n  -> permission denied: add yourself to the i2c group"
                    " (sudo usermod -aG i2c $USER, then log in again) or use sudo")
        return f"{exc}\n  -> permission denied, start it with sudo: sudo .venv/bin/python {sys.argv[0]}"
    if args.backend == "sysfs":
        if isinstance(exc, LookupError):
            return (f"{exc}\n  -> hardware PWM is not enabled or has another chip number."
                    "\n     Run with --list and see doc/servo-wiring.md")
        if code in (errno.EINVAL, errno.EIO, errno.ENODEV):
            return (f"{exc}\n  -> the PWM driver rejected the channel. On the Orange Pi Zero 3W each"
                    " channel needs its overlay:"
                    f"\n     add 'overlays=pwm{args.pan} pwm{args.tilt}' to /boot/orangepiEnv.txt"
                    " and reboot (see doc/servo-wiring.md)")
        if code == errno.EBUSY:
            return f"{exc}\n  -> the channel is already used by another driver or overlay"
    if args.backend == "pca9685":
        if code == errno.ENOENT:
            return (f"{exc}\n  -> /dev/i2c-{args.i2c_bus} does not exist: I2C is not enabled"
                    " (overlay i2c0, see doc/servo-wiring.md) or try --list")
        if code in (errno.EREMOTEIO, errno.EIO, errno.ENXIO):
            return (f"{exc}\n  -> no PCA9685 answered at {args.i2c_addr:#04x} on bus {args.i2c_bus}."
                    f"\n     Is the HAT plugged in? Scan with: sudo i2cdetect -y {args.i2c_bus}"
                    "\n     (servos on the Orange Pi's own PWM pins: use --backend sysfs)")
    return str(exc)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list:
        list_hardware()
        return 0

    os.environ.setdefault("ESCDELAY", "25")  # react to Esc immediately
    # On kill or a dropped SSH session, still release the servos and free the PWM channels.
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(1))

    with contextlib.ExitStack() as stack:
        try:
            pan_out, tilt_out = open_outputs(args, stack)
            servos = [
                Servo("pan", pan_out, args.min_us, args.max_us, args.center_us, args.invert_pan),
                Servo("tilt", tilt_out, args.min_us, args.max_us, args.center_us, args.invert_tilt),
            ]
            for s in servos:
                s.hold()  # move to center
        except (OSError, LookupError, TimeoutError, ImportError, ValueError) as exc:
            print(f"error: cannot start the {args.backend} backend: {explain_open_error(args, exc)}",
                  file=sys.stderr)
            return 1

        title = f"AdlerAuge servo control - {args.backend} backend, {args.freq:g} Hz"
        try:
            curses.wrapper(run_ui, servos, title, args.step)
        except KeyboardInterrupt:  # Ctrl+C
            pass
        except OSError as exc:
            print(f"error: {explain_open_error(args, exc)}", file=sys.stderr)
            return 1
    print("Servos released.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
