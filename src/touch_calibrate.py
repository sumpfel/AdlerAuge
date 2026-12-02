#!/usr/bin/env python3
"""Calibrate the touch panel of the 3.5" TFT, then try it out by drawing on it.

Touch the five crosses one after another; a fingernail or a stylus is most exact.
The result is saved in touch-calibration.json and used by all programs, the mirror too.

    sudo .venv/bin/python src/touch_calibrate.py
    sudo .venv/bin/python src/touch_calibrate.py --test     # only draw, keep the calibration

Wiring: doc/wiring.md
"""

import argparse
import contextlib
import errno
import math
import signal
import statistics
import sys
import time

from PIL import Image, ImageDraw, ImageFont

from display import (ScreenBusy, add_screen_arguments, add_touch_arguments, screen_from_args,
                     touch_from_args)
from display.touch import CALIBRATION_FILE, fit_calibration, save_calibration, to_screen

INSET = 30            # distance of the crosses from the edges
POLL_S = 0.01
RELEASED_POLLS = 5    # this many polls without touch end a tap
CLEAR_BOX = 70        # width of the "clear" field in the top-right corner (test)
TEXT, DIM, CROSS, INK = (235, 235, 235), (130, 140, 150), (255, 90, 70), (90, 200, 255)


def targets(size: tuple[int, int]) -> list[tuple[int, int]]:
    w, h = size
    return [(INSET, INSET), (w - INSET, INSET), (w - INSET, h - INSET), (INSET, h - INSET),
            (w // 2, h // 2)]


def target_picture(size, point, text: str) -> Image.Image:
    img = Image.new("RGB", size)
    d = ImageDraw.Draw(img)
    x, y = point
    d.line((x - 15, y, x + 15, y), fill=CROSS, width=2)
    d.line((x, y - 15, x, y + 15), fill=CROSS, width=2)
    d.ellipse((x - 6, y - 6, x + 6, y + 6), outline=CROSS, width=2)
    d.text((size[0] // 2, size[1] // 2 + 40), text, fill=TEXT, anchor="mm",
           font=ImageFont.load_default(18))
    return img


def wait_for_tap(touch) -> tuple[float, float]:
    """Wait for one touch and release. Returns the raw position (median while pressed)."""
    samples, released = [], 0
    while True:
        raw = touch.read_raw()
        if raw is not None:
            samples.append(raw)
            released = 0
        elif samples:
            released += 1
            if released >= RELEASED_POLLS:
                if len(samples) >= 5:
                    break
                samples = []  # too short to be sure, wait for the next one
        time.sleep(POLL_S)
    quarter = len(samples) // 4  # pressing and lifting give the worst readings
    middle = samples[quarter:len(samples) - quarter]
    return statistics.median(s[0] for s in middle), statistics.median(s[1] for s in middle)


def calibrate(screen, touch) -> float:
    """Ask for the five crosses, save the calibration. Returns the mean error in pixels."""
    points = targets(screen.size)
    raw = []
    for i, point in enumerate(points, 1):
        screen.show(target_picture(screen.size, point, f"Touch the cross ({i}/{len(points)})"))
        raw.append(wait_for_tap(touch))
    calibration = fit_calibration(raw, points)
    save_calibration(calibration, screen.size, touch.rotation)
    touch.calibration = calibration
    errors = [math.dist(to_screen(calibration, r), p) for r, p in zip(raw, points)]
    for r, p, e in zip(raw, points, errors):
        print(f"  cross at {p}: raw ({r[0]:.0f}, {r[1]:.0f}), off by {e:.1f} px")
    print(f"Saved {CALIBRATION_FILE}")
    return statistics.mean(errors)


def draw_test(screen, touch, note: str) -> None:
    """Draw where the screen is touched, until Ctrl+C."""
    w, h = screen.size
    font = ImageFont.load_default(14)

    def blank() -> Image.Image:
        img = Image.new("RGB", screen.size)
        d = ImageDraw.Draw(img)
        d.text((8, 8), f"Draw!  {note}", fill=DIM, font=font)
        d.rectangle((w - CLEAR_BOX, 0, w - 1, 28), outline=DIM)
        d.text((w - CLEAR_BOX // 2, 14), "clear", fill=TEXT, font=font, anchor="mm")
        return img

    canvas = blank()
    screen.show(canvas)
    last = None
    while True:
        point = touch.read()
        if point is None:
            last = None
        elif point[0] >= w - CLEAR_BOX and point[1] <= 28:
            canvas, last = blank(), None
            screen.show(canvas)
        else:
            d = ImageDraw.Draw(canvas)
            if last is not None:
                d.line((*last, *point), fill=INK, width=3)
            x, y = point
            d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=INK)
            last = point
            screen.show(canvas)
        time.sleep(POLL_S)


def explain_error(exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    if code in (errno.EACCES, errno.EPERM):
        return f"{exc}\n  -> permission denied, start it with sudo"
    if code == errno.EBUSY:
        return f"{exc}\n  -> that pin is already used by another program, driver or overlay"
    return str(exc)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Calibrate the touch panel, then draw on it to try it out.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--test", action="store_true", help="only draw, keep the saved calibration")
    add_screen_arguments(p)
    add_touch_arguments(p)
    args = p.parse_args(argv)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(0))

    with contextlib.ExitStack() as stack:
        try:
            screen = stack.enter_context(screen_from_args(args, name="touch_calibrate"))
            touch = stack.enter_context(touch_from_args(args, screen))  # after the screen
        except (OSError, ScreenBusy, ValueError) as exc:
            print(f"error: cannot start: {explain_error(exc)}", file=sys.stderr)
            return 1
        try:
            if args.test:
                note = "" if touch.calibrated else "(not calibrated)"
            else:
                note = f"Calibrated, off by {calibrate(screen, touch):.1f} px."
            print("Draw on the screen to try it out, Ctrl+C to quit.")
            draw_test(screen, touch, note + "  Ctrl+C quits.")
        except KeyboardInterrupt:
            pass
        except (OSError, ValueError) as exc:
            print(f"error: {explain_error(exc)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
