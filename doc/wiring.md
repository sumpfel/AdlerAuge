# Wiring: 28BYJ-48 stepper (pan) + SG90 servo (tilt) on the Orange Pi Zero 3W

The Orange Pi controls both motors itself, without a motor controller board:

- **pan:** 28BYJ-48 stepper. The Pi generates the step sequence on 4 GPIO pins.
- **tilt:** SG90 servo. The Pi generates the pulse on its hardware PWM pin 7.

## Why the ULN2003 board is still needed

Each coil of the 28BYJ-48 draws about 100 mA at 5 V. A GPIO pin gives a few mA at 3.3 V.
When a coil switches off, it also produces a voltage spike that destroys an unprotected pin.
So the coils can **not** be connected to the Orange Pi directly.

The small ULN2003 board that comes with the 28BYJ-48 is not a controller. It contains
only 4 transistor switches with protection diodes, and no logic. The Orange Pi still
decides every single step. Without that board you would need 4 transistors plus 4 diodes,
which is the same circuit built by hand.

The SG90 is different. Its signal input draws almost no current, so it connects
directly to pin 7.

## Parts

| | 28BYJ-48 (5 V version) | SG90 |
|---|---|---|
| Voltage | 5 V | 4.8–6 V (5 V is fine) |
| Current | ~100 mA per active coil, so 100–200 mA while moving | ~10 mA idle, 100–250 mA moving, up to ~650 mA when blocked |
| Motion | 4096 half-steps per turn (gear 1:64, ≈ 0.09° per step), up to ~15 rpm | 1000–2000 µs ≈ ±45°, roughly 500–2400 µs for the full ~180° |
| Signal | ULN2003 inputs IN1–IN4, 3.3 V is enough | 3.3 V PWM at 50 Hz works |

## Power

Both motors run on **5 V**. A separate **5 V supply with at least 2 A** is best. Examples:
- a USB power supply with a cut USB cable,
- a 5 V step-down converter from 7–12 V.

**Connect its − to an Orange Pi GND pin**, otherwise the signals have no reference.
Put a **470–1000 µF capacitor** (≥ 10 V) across 5 V and GND close to the motors.

For a first test you can take the 5 V from the Orange Pi's pins 2/4 instead. Only do this
if the Pi's own power supply is strong (5 V, at least 3 A). These motors are small, but the
servo's current peaks can still make the Pi reset. If the Pi reboots when the motors
move, switch to a separate supply.

The script switches the stepper coils off whenever the stepper stands still. The gearbox
holds the position, and this saves power and heat. `--pan-hold` keeps them powered.

## Wiring

**Remove the Adafruit servo HAT first** (with the Pi switched off). It is not needed any
more and covers the pins.

```
   5 V supply (>= 2 A)
     +  ──┬──────────────────── ULN2003 board  +   (5-12V)
          ├──────────────────── SG90 red
          └──[ 1000 uF ]──┐
     −  ──┬───────────────┴──── ULN2003 board  −
          ├──────────────────── SG90 brown
          └──────────────────── Orange Pi pin 14 (GND)

   Orange Pi pin 11 (PB0)  ───── ULN2003 IN1
   Orange Pi pin 12 (PB5)  ───── ULN2003 IN2
   Orange Pi pin 13 (PB1)  ───── ULN2003 IN3
   Orange Pi pin 15 (PE11) ───── ULN2003 IN4
   Orange Pi pin 7  (PB4)  ───── SG90 orange (signal)

   28BYJ-48 white 5-pin plug ─── ULN2003 board socket
```

Header (top view, pin 1 at the corner with the square pad):

```
            3.3V   1 | 2   5V
                   3 | 4   5V
     SG90 signal   7 | 8
             GND   9 | 10
             IN1  11 | 12  IN2
             IN3  13 | 14  GND  <- supply −
             IN4  15 | 16
```

- If the ULN2003 board has a jumper next to the power pins, it must be set. It switches
  the motor power on.
- The board's 4 LEDs show which coils are on, which is handy for checking the wiring.
- If the stepper turns the wrong way, use `--invert-pan`. If it only buzzes, check the
  order of IN1–IN4.
- Other pins are possible with `--stepper-pins`. Use free pins from `gpio readall`, and
  not pins 3/5/7/8/10.

## Overlay

The servo needs hardware PWM on pin 7, which is the overlay `pwm0`. It is already
enabled on this Orange Pi. On a fresh system, back up `/boot/orangepiEnv.txt` and add:

```
overlays=pwm0
```

Then reboot. The GPIO pins for the stepper need no overlay.

## Run

```
sudo .venv/bin/python src/manual_control.py
```

- **sudo** is needed because GPIO and PWM are only accessible to root on this image.
- **Start position:** the stepper has no position sensor, so wherever it stands at start is
  0°. Turn the camera to its home direction by hand before starting, with the motors off.
  `C` drives back there.
- **Pan limit:** pan stops at ±180° from the start, so the camera cable cannot wind up.
  Change it with `--pan-limit` (0 = no limit).
- **Angles:** many 28BYJ-48 are geared 1:63.684 instead of 1:64. If a full turn
  (`--pan-limit 0`, then 360°) comes out a little short or long, try `--gear-ratio 63.684`.
- **Tilt:** both motors start centered. A servo that buzzes at the end of its range is
  pushing against its end stop. Press Space to release it, then narrow
  `--tilt-min-us/--tilt-max-us`.
- **No hardware:** `--dummy` runs everything without hardware, e.g. on the PC.

## Pinout source

GPIO and PWM pins were checked on the board with `gpio readall` and the device tree
(`sun60i-a733-orangepi-zero3w.dtb`). On this board, pin 7 = PB4 = PWM0_0 = `pwmchip0`
channel 0.
