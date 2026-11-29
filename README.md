# AdlerAuge
A computervision project that uses servos to fillm and follow birs automatically

## Setup

Works the same on the PC and on the Orange Pi:

```
git clone git@github.com:sumpfel/AdlerAuge.git
cd AdlerAuge
./setup.sh
```

`setup.sh` creates `.venv` and installs `requirements.txt`. Run it again whenever
`requirements.txt` changes: it only installs what is missing. Options:
`--upgrade` updates all packages, `--recreate` rebuilds the venv from scratch.

## Hardware

- Orange Pi Zero 3W
- pan: 28BYJ-48 stepper motor (5 V) with its ULN2003 driver board
- tilt: Tower Pro SG90 micro servo

The Orange Pi controls both directly: no motor controller board.
Wiring, power supply and setup: [doc/wiring.md](doc/wiring.md)

## Manual control

Turn and tilt the camera with the arrow keys (or WASD):

```
sudo .venv/bin/python src/manual_control.py           # on the Orange Pi
.venv/bin/python src/manual_control.py --dummy        # anywhere, no hardware
.venv/bin/python src/manual_control.py --help         # all options
```

The motor code is in [src/pantilt.py](src/pantilt.py), so the bird tracker can use it too.
