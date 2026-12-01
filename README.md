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
- pan: 28BYJ-48 stepper motor (5 V) on a stepper driver board
- tilt: Tower Pro SG90 micro servo
- weather: DHT11 temperature and humidity sensor

Wiring: [doc/wiring.md](doc/wiring.md)

## Manual control

Turn and tilt the camera with the arrow keys (or WASD). Temperature and humidity are
shown below:

```
sudo .venv/bin/python src/manual_control.py           # on the Orange Pi
.venv/bin/python src/manual_control.py --dummy        # anywhere, no hardware
.venv/bin/python src/manual_control.py --help         # all options
```

## Code

```
src/
├── manual_control.py   keyboard control (run this)
├── pins/               Orange Pi pins: gpio.py, pwm.py, dummy.py (no hardware)
├── motors/             stepper.py (pan) and servo.py (tilt)
└── weather/            dht11.py: temperature and humidity
```

Programs are files in `src/`, libraries are folders (packages).

The bird tracker can import `motors` and `weather` the same way `manual_control.py` does.
