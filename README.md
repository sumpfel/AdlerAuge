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

## Servo test

Move the pan and tilt servos with the arrow keys (or WASD):

```
.venv/bin/python src/servo_control.py                         # Orange Pi + Adafruit servo HAT
sudo .venv/bin/python src/servo_control.py --backend sysfs    # servos on the Pi's PWM pins 7/32
.venv/bin/python src/servo_control.py --backend dummy         # anywhere, no hardware
.venv/bin/python src/servo_control.py --help                  # all options
```

Wiring, power supply and how to enable PWM: [doc/servo-wiring.md](doc/servo-wiring.md)
