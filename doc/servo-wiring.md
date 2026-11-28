# Servo wiring: Orange Pi Zero 3W + 2× Modster MEX 645MG BB HV

There are two ways to connect the servos:

- **A: Adafruit 16-channel servo HAT** (current setup, script default)
- **B: directly on the Orange Pi's PWM pins** 7 and 32 (`--backend sysfs`)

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
   random reboots and SD card corruption.
2. **The grounds must be connected.** Servo supply − must connect to Orange Pi GND, otherwise the
   signal has no reference. The HAT does this for you through the header.
3. Put a **470–1000 µF electrolytic capacitor** (≥ 10 V) across + and − close to the servos.

## A: Adafruit 16-Channel PWM/Servo HAT

The HAT (Adafruit #2327) carries a PCA9685 chip. From the header it only uses I2C
(pins 3/5), 3.3 V and GND, which sit in the same places on the Zero 3W as on a
Raspberry Pi. Tested on the board: the HAT answers at `0x40` on `/dev/i2c-0`, and
the script's settings read back correctly from the chip.

1. Plug the HAT onto the 40-pin header **while the Orange Pi is switched off**.
2. Servo power: **exactly 6.0 V** into the HAT's terminal block (or its DC jack, not both),
   at least 3 A. That is the only voltage both parts accept: the HAT is rated for 5–6 V,
   the servos for 6–7.4 V. Never put 7.4 V on the HAT.
3. Capacitor: Adafruit suggests about 100 µF per servo, soldered into the HAT's capacitor spot.
4. Servos: pan on **channel 0**, tilt on **channel 1**. Match the wire colors to the
   labels on the HAT (brown/black = GND).
5. I2C on pins 3/5 needs the overlay `i2c0` (see [Overlays](#overlays)). The bus then
   appears as `/dev/i2c-0`.
6. Check: `sudo i2cdetect -y 0` shows `40`, plus `70` (the chip's "all call" address).

To run the script without sudo, your user must be in the `i2c` group:
`sudo usermod -aG i2c $USER`, then log out and back in.

Adafruit's own ServoKit/Blinka libraries are made for the Raspberry Pi. The script does
not need them, because it talks to the PCA9685 directly. Any other PCA9685 board works
the same way: VCC → pin 1, GND → pin 6, SDA → pin 3, SCL → pin 5.

## B: Servos on the Orange Pi's PWM pins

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
   tilt servo orange --[330R]-- pin 32  PD1  PWM0_1   --tilt 1
   supply -  ------------------ pin 6   GND  (or 9, 14, 20, 25, 30, 34, 39)
```

- The 330 Ω series resistors are optional. They protect the GPIO pin if something goes wrong.
- The Orange Pi's signal is 3.3 V, and digital servos normally accept that. If a servo does not
  react reliably, add a level shifter (e.g. a 74AHCT125 powered from 5 V).
- Hardware PWM needs root: run the script with `sudo`.

Pins 7 and 32 were checked on the board with `gpio readall` and the device tree, and both
channels enable without errors. All PWM pins are on `pwmchip0` (controller `2527000.pwm`).
Channel N is PWM0_N and is switched on by the overlay `pwmN`:

| Pin | GPIO | PWM | Overlay | Script option |
|---|---|---|---|---|
| **7** | PB4 | PWM0_0 | `pwm0` | `--pan 0` (default) |
| **32** | PD1 | PWM0_1 | `pwm1` | `--tilt 1` (default) |
| 33 | PD3 | PWM0_3 | `pwm3` | `3` |
| 35 | PB6 | PWM0_8 | `pwm8` | `8` |
| 36 | PD2 | PWM0_2 | `pwm2` | `2` |
| 37 | PD4 | PWM0_4 | `pwm4` | `4` |
| 40 | PB7 | PWM0_9 | `pwm9` | `9` |

`pwmchip0` always shows up in `--list`, but a channel only works once its overlay is
loaded. Without it, writes fail with "Invalid argument" / "I/O error". While the
script runs, `gpio readall` shows pin 7 as `ALT2` and pin 32 as `ALT7`.

## Overlays

Overlays are set in `/boot/orangepiEnv.txt`. First back the file up
(`sudo cp /boot/orangepiEnv.txt /boot/orangepiEnv.txt.bak`), then add one `overlays=`
line with the names separated by spaces, and reboot:

```
overlays=pwm0 pwm1 i2c0
```

`i2c0` is for the HAT (option A). `pwm0 pwm1` are for option B and do not get in the
HAT's way.

## Run

```
.venv/bin/python src/servo_control.py                        # A: servo HAT
sudo .venv/bin/python src/servo_control.py --backend sysfs    # B: PWM pins 7 + 32
```

- On start, both servos move to the center (1520 µs).
- The default range is 1020–2020 µs, roughly ±45°. Widen it carefully with
  `--min-us/--max-us`. A servo that buzzes at the end is pushing against its end stop.
  Press Space to release it, then reduce the range.
- If a direction feels backwards, use `--invert-pan` or `--invert-tilt`.

## Sources

- Servo specs: [modster.at](https://modster.at/komponenten-zubehoer/servos/2265/servo-mex-645mg-bb-hv-digital-modster),
  [abx-rc.at](https://www.abx-rc.at/modster-servo-mex-645mg-bb-hv-digital-modster)
- Servo HAT: [adafruit.com/product/2327](https://www.adafruit.com/product/2327),
  [powering servos](https://learn.adafruit.com/adafruit-16-channel-pwm-servo-hat-for-raspberry-pi/powering-servos)
- Zero 3W pin table: [playwithcircuit.com](https://playwithcircuit.com/getting-started-with-orange-pi-zero-3w/),
  confirmed on the board with `gpio readall` and the device tree (`sun60i-a733-orangepi-zero3w.dtb`)
