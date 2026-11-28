# Servo wiring: Orange Pi Zero 3W + 2× Modster MEX 645MG BB HV

## Servo specs

Modster MEX 645MG BB HV Digital (MD10101):

| | |
|---|---|
| Voltage | **6.0 – 7.4 V** (HV) |
| Torque | 12.8 kg·cm @ 6 V, 14.6 kg·cm @ 7.4 V |
| Speed | 0.18 s/60° @ 6 V |
| Neutral pulse | 1520 µs, accepts up to 330 Hz |
| Connector | JR: brown/black = −, red = +, orange/yellow/white = signal |

## Power

**5 V is below the rated range.** HV servos usually still move at 5 V, just slower and
weaker. A light camera pan/tilt head needs little torque, so 5 V may work for testing.
But it is not guaranteed: when the voltage sags during a move, the servo can twitch or
reset. If the servos misbehave, suspect the 5 V first.

**Recommended: 6.0 V from a separate supply, rated at least 3 A** (5 A to be safe). For example:

- a step-down converter or UBEC set to 6.0 V, fed from a 7–12 V power supply, or
- a 5× NiMH AA pack (6 V).
- Do **not** connect a 2S LiPo directly. Fully charged it gives 8.4 V, above the 7.4 V maximum.

Rules:

1. **Never power the servos from the Orange Pi's 5 V pins (2/4).** The current spikes
   (roughly 1–2.5 A per servo while starting or blocked) make the board brown out:
   random reboots and SD card corruption. If you use 5 V, still use a separate 5 V / 3 A supply.
2. **Connect the grounds.** Connect servo supply − to an Orange Pi GND pin. Without a shared ground
   the signal has no reference.
3. Put a **470–1000 µF electrolytic capacitor** (≥ 10 V) across + and − close to the servos.

## Wiring

```
              servo supply 6 V, >= 3 A
                  +               -
                  |               |
                  +---[1000 uF]---+
                  |               |
   pan servo:    red            brown --+
   tilt servo:   red            brown --+
                                        |
                       Orange Pi Zero 3W, 40-pin header
   pan  servo orange --[330R]-- pin 7   PB4  PWM0_0   --pan 0
   tilt servo orange --[330R]-- pin 32  PD1  PWM0_1   --tilt 1   (verify, see below)
   supply -  ------------------ pin 6   GND  (or 9, 14, 20, 25, 30, 34, 39)
```

- The 330 Ω series resistors are optional. They protect the GPIO pin if something goes wrong.
- The Orange Pi's signal is 3.3 V, and digital servos normally accept that. If a servo does not
  react reliably, add a level shifter (e.g. a 74AHCT125 powered from 5 V).

### Check the pinout before wiring

The Zero 3W (Allwinner A733) is new, and I could not check the PWM table in the
official manual. Two community sources agree that **pin 7 = PWM0_0**. For the other
pins they disagree. One lists:

| Pin | GPIO | PWM |
|---|---|---|
| 7 | PB4 | PWM0_0 |
| 32 | PD1 | PWM0_1 |
| 33 | PD3 | PWM0_3 |
| 35 | PB6 | PWM0_8 |
| 36 | PD2 | PWM0_2 |
| 37 | PD4 | PWM0_4 |
| 40 | PB7 | PWM0_9 |

The other says PD1–PD7 are not on the header. Check the 40-pin table in the official
*Orange Pi Zero 3W user manual* before wiring the tilt servo. If you use another
PWM0_N pin, start the script with `--tilt N`.

## Enable hardware PWM

1. `.venv/bin/python src/servo_control.py --list` shows all PWM controllers. If there is a
   `pwmchip` with 10 channels, PWM is already enabled. Community reports mention
   pwmchip0/10/20 with 10 channels each, and PWM0 is most likely `--chip 0`.
2. If no pwmchip is listed, look for a PWM overlay:
   `ls /boot/dtb*/allwinner/overlay/ | grep -i pwm`
   Add its name without the `sun60i-a733-` prefix and the `.dtbo` suffix to the
   `overlays=` line in `/boot/orangepiEnv.txt` (names are separated by spaces). Then reboot.
   `sudo orangepi-config` → *System → Hardware* can do the same.
3. Run `--list` again.

## Run

```
sudo .venv/bin/python src/servo_control.py
```

- On start, both servos move to the center (1520 µs).
- The default range is 1020–2020 µs, roughly ±45°. Widen it carefully with
  `--min-us/--max-us`. A servo that buzzes at the end is pushing against its end stop.
  Press Space to release it, then reduce the range.
- If a direction feels backwards, use `--invert-pan` or `--invert-tilt`.

## Alternative: PCA9685 servo board

If hardware PWM is a hassle, a PCA9685 board (about €5, 16 channels) on I2C works on
any board:

| PCA9685 | Connect to |
|---|---|
| VCC | pin 1 (3.3 V) |
| GND | pin 6 (GND) |
| SDA | pin 3 (TWI0_SDA) |
| SCL | pin 5 (TWI0_SCK) |
| V+ terminal | servo supply + (6 V), and supply − to the board's GND terminal |
| Servos | channels 0 and 1 |

To find the bus, run `i2cdetect -y N` for each bus from `--list` and look for address `40`.
Then start the script:
`sudo .venv/bin/python src/servo_control.py --backend pca9685 --i2c-bus N`

## Sources

- Servo specs: [modster.at](https://modster.at/komponenten-zubehoer/servos/2265/servo-mex-645mg-bb-hv-digital-modster),
  [abx-rc.at](https://www.abx-rc.at/modster-servo-mex-645mg-bb-hv-digital-modster)
- Zero 3W pin table: [playwithcircuit.com](https://playwithcircuit.com/getting-started-with-orange-pi-zero-3w/)
- Pin 7 = PWM0_0, overlay location: [nickyg666/orangepi-zero3w-ili9486-display](https://github.com/nickyg666/orangepi-zero3w-ili9486-display)
- pwmchip0/10/20: [zhanzr/orangepi-zero3w-prj](https://github.com/zhanzr/orangepi-zero3w-prj)
