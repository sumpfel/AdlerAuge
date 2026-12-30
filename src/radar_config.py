#!/usr/bin/env python3
"""Show or limit the area in which the radars report targets. The sensors keep it.
Stop the website first: sudo systemctl stop adlerauge-radar (and start it again after).

    python3 src/radar_config.py                              # show all
    python3 src/radar_config.py front --range 4 --angle 45   # 4 m, 45° to each side
"""

import argparse
from functools import partial

from radar import PORT, SENSORS
from radar.config import Connection

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
names = {s.name: i for i, s in SENSORS.items()}
parser.add_argument("sensor", nargs="?", choices=names, help="default: all")
parser.add_argument("--range", type=float, help="metres, 0.5 to 6")
parser.add_argument("--angle", type=float, help="degrees to each side, 5 to 60")
parser.add_argument("--port", default=PORT)
args = parser.parse_args()
if args.range is not None and not 0.5 <= args.range <= 6:
    parser.error("--range must be 0.5 to 6")
if args.angle is not None and not 5 <= args.angle <= 60:
    parser.error("--angle must be 5 to 60")

try:
    connection = Connection(args.port)
except OSError as e:
    parser.exit(1, f"{args.port}: {e.strerror}\n")

failed = False
for name in [args.sensor] if args.sensor else names:
    number = names[name]
    model = SENSORS[number].model
    ask = partial(connection.ask, number)
    try:
        metres, angle = model.get_area(ask)
        if args.range is not None or args.angle is not None:
            metres = metres if args.range is None else args.range
            angle = angle if args.angle is None else args.angle
            model.set_area(ask, metres, angle)
            metres, angle = model.get_area(ask)
        print(f"{name:5}  {metres:.1f} m  ±{angle:.0f}°")
    except OSError as e:
        failed = True
        print(f"{name:5}  {e}")
raise SystemExit(failed)
