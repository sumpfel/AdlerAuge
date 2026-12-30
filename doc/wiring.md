# Wiring

## Diagram

Numbers are Orange Pi header pins. Power (5V, 3.3V, GND) is listed at the bottom.

```mermaid
flowchart LR
    PI["<b>Orange Pi Zero 3W</b>"]

    STEP["Stepper driver<br>28BYJ-48"]
    SERVO["Servo SG90"]
    COMP["Compass GY-271"]

    SPI(["SPI3 bus<br>19 MOSI · 21 MISO · 23 SCK"])
    SCREEN["Screen ILI9488"]
    TOUCH["Touch XPT2046"]
    SD["SD card slot"]
    EYEL["Left eye GC9A01"]
    EYER["Right eye GC9A01"]

    I2S(["I2S0 bus<br>12 BCLK · 35 LRCK"])
    MIC1["Mic 1 INMP441<br>L/R to GND"]
    MIC2["Mic 2 INMP441<br>L/R to 3.3V"]
    AMPL["Amp left MAX98357A<br>SD to 5V"]
    AMPR["Amp right MAX98357A<br>SD via 470 kΩ to 5V"]

    ESP["<b>ESP32-C3 Super Mini</b>"]
    PRES["Front radar<br>LD2460"]
    RADR["Right radar<br>LD2450"]
    RADL["Left radar<br>LD2450"]
    DHT["DHT11"]
    BTN["Buttons 1-3"]

    PI ---|"11 · 32 · 13 · 15<br>IN1-IN4"| STEP
    PI ---|"7"| SERVO
    PI ---|"3 SDA · 5 SCL"| COMP
    PI === SPI
    SPI ---|"24 CS · 29 DC<br>31 RESET · 33 LED"| SCREEN
    SPI ---|"37 T_CS · 36 T_IRQ"| TOUCH
    SPI ---|"16 SD_CS"| SD
    SPI ---|"27 CS · 29 DC"| EYEL
    SPI ---|"28 CS · 29 DC"| EYER
    PI === I2S
    I2S ---|"38 SD"| MIC1
    I2S ---|"38 SD"| MIC2
    I2S ---|"40 DIN"| AMPL
    I2S ---|"40 DIN"| AMPR
    PI ---|"USB cable"| ESP
    ESP ---|"GPIO 0 · 1 (UART)"| PRES
    ESP ---|"GPIO 4 · 20 (UART)"| RADR
    ESP ---|"GPIO 10 · 21 (UART)"| RADL
    ESP ---|"GPIO 3"| DHT
    ESP ---|"GPIO 5 · 6 · 7"| BTN
```

## Overview (40-pin header)

![orange-pi pinout](image.png)

| Used for | Pin | Pin | Used for |
|---|---|---|---|
| 3.3V | 1 | 2 | 5V |
| compass SDA | 3 | 4 | 5V |
| compass SCL | 5 | 6 | GND |
| servo signal | 7 | 8 | console TX (leave free) |
| GND | 9 | 10 | console RX (leave free) |
| stepper IN1 | 11 | 12 | I2S BCLK: mics + amps |
| stepper IN3 | 13 | 14 | GND |
| stepper IN4 | 15 | 16 | SD_CS |
| 3.3V | 17 | 18 | (avoid, high at boot) |
| SPI MOSI: screen, touch, SD, eyes | 19 | 20 | GND |
| SPI MISO: touch, SD | 21 | 22 | **free** |
| SPI SCK: screen, touch, SD, eyes | 23 | 24 | screen CS |
| GND | 25 | 26 | SPI CS1 (taken) |
| left eye CS | 27 | 28 | right eye CS |
| DC: screen + eyes | 29 | 30 | GND |
| screen RESET | 31 | 32 | stepper IN2 |
| screen LED | 33 | 34 | GND |
| I2S LRCK: mics + amps | 35 | 36 | touch T_IRQ |
| touch T_CS | 37 | 38 | I2S DIN: mics |
| GND | 39 | 40 | I2S DOUT: amps |

Free: 22. More inputs and outputs go on the ESP32-C3 (USB, below).

5V, 3.3V and GND are not fixed: see [Power](#power) at the bottom.

## Stepper (28BYJ-48)

Plug the motor's white plug into the driver board, then:

| Driver board | Orange Pi pin |
|---|---|
| IN1 | 11 |
| IN2 | 32 |
| IN3 | 13 |
| IN4 | 15 |
| + | 5V |
| − | GND |

## Servo (SG90)

| SG90 wire | Orange Pi pin |
|---|---|
| orange (signal) | 7 |
| red | 5V |
| brown | GND |

## Screen (3.5" TFT KMRTM35018-SPI, ILI9488)

| Display | Orange Pi pin |
|---|---|
| VCC | 3.3V |
| GND | GND |
| CS | 24 |
| RESET | 31 |
| DC/RS | 29 |
| SDI (MOSI) | 19 |
| SCK | 23 |
| LED | 33 |
| SDO (MISO) | not connected |

Touch:

| Touch | Orange Pi pin |
|---|---|
| T_CLK | 23 (together with SCK) |
| T_CS | 37 |
| T_DIN | 19 (together with SDI) |
| T_DO | 21 |
| T_IRQ | 36 |

SD card slot (only when you use it):

| SD | Orange Pi pin |
|---|---|
| SD_CS | 16 |
| SD_MOSI | 19 (together with SDI) |
| SD_MISO | 21 (together with T_DO) |
| SD_SCK | 23 (together with SCK) |

## Eyes (2× 1.28" round 240x240, GC9A01)

Both eyes share all wires except CS:

| Eye | Orange Pi pin |
|---|---|
| VCC | 3.3V |
| GND | GND |
| SCL | 23 (together with screen SCK) |
| SDA | 19 (together with screen SDI) |
| DC | 29 (together with screen DC) |
| CS | left eye: 27, right eye: 28 |
| RST | 3.3V |
| BLK (if there) | not connected |

## Compass (I2C, e.g. GY-271)

| Compass | Orange Pi pin |
|---|---|
| VCC | 3.3V |
| GND | GND |
| SDA | 3 |
| SCL | 5 |
| DRDY | not connected |

## Microphones (2× I2S, e.g. INMP441)

Both mics share all wires except L/R:

| Mic | Orange Pi pin |
|---|---|
| VDD | 3.3V |
| GND | GND |
| SCK | 12 |
| WS | 35 |
| SD | 38 |
| L/R | mic 1: GND, mic 2: 3.3V |

## Speakers (2× I2S amp, e.g. MAX98357A, stereo)

Both amps share all wires except SD, which picks the channel:

| Amp | Orange Pi pin |
|---|---|
| VIN | 5V |
| GND | GND |
| BCLK | 12 (together with mic SCK) |
| LRC | 35 (together with mic WS) |
| DIN | 40 |
| SD | left amp: 5V, right amp: 470 kΩ resistor to 5V |
| GAIN | not connected |

## ESP32-C3 Super Mini (USB): radars, DHT11, buttons

Plug the ESP32-C3 into a USB port of the Orange Pi (the hub is fine). These parts are
wired to the ESP32-C3, not to the Orange Pi:

| Part | ESP32-C3 pin |
|---|---|
| front radar (HLK-LD2460) Tx2 | GPIO 0 |
| front radar Rx2 | GPIO 1 |
| front radar Tx1, Rx1, VDD33, IO pins | not connected |
| right radar (HLK-LD2450, upside down) TX | GPIO 4 |
| right radar RX | GPIO 20 |
| left radar (HLK-LD2450) TX | GPIO 10 |
| left radar RX | GPIO 21 |
| DHT11 out (DATA) | GPIO 3 |
| button 1 | GPIO 5 |
| button 2 | GPIO 6 |
| button 3 | GPIO 7 |

No free pins left (2, 8, 9 are boot pins: better leave them).

## Notes

- Power the DHT11 from 3.3V, not 5V: with 5V its DATA line puts 5V on the ESP32's GPIO 3.
- A bare DHT11 with 4 legs (no small board) needs a 10 kΩ resistor between VCC and DATA.
- Leave the display's SDO (MISO) unconnected: it never lets go of the line and would
  disturb the touch and the SD card.
- LED goes through a transistor on the module. If yours has none, put LED on 3.3V and
  start the programs with `--backlight-pin none`.
- Keep the eye cables short: they share the screen's fast SPI wires.
- Mount the compass on the turning plate, as far as you can from the stepper, servo and
  speaker (magnets).
- Buttons: the other leg goes to GND. No resistor needed (the ESP32's pull-up is used).
- Right amp: SD should measure 0.8–1.4 V. Above that it plays left, below 0.8 V both
  channels mixed.
- Don't connect the LD2460's VDD33 pin: it is powered from 5V.
- If the Pi reboots when the motors move or the speakers are loud, feed the motors and
  amps straight from the 5V supply, not through the Pi's pins (see Power).
- `/boot/orangepiEnv.txt` needs `overlays=pwm0 i2c0 spi3-cs0-cs1-spidev` (pin 7, the
  compass, the screen and eyes). That is already set on this Pi.
- Mics and speakers need the I2S sound card: `sudo i2s/install.sh`, then reboot (once).

## Power

Use any pin of the right kind, or a breadboard rail fed from one.
On the Orange Pi: 5V = 2, 4 · 3.3V = 1, 17 · GND = 6, 9, 14, 20, 25, 30, 34, 39.

The Orange Pi can also be powered this way instead of USB-C: a regulated 5V supply
(5 A or more for everything) on the 5V rail, the rail to pins 2 + 4, and GND to GND.
Then never plug in USB-C power as well. Pins 2 + 4 have no fuse, so check + and − twice.

5V:
- stepper driver +
- servo red
- left amp VIN, SD
- right amp VIN, 470 kΩ resistor to SD

3.3V:
- screen VCC
- left eye VCC, RST
- right eye VCC, RST
- compass VCC
- mic 1 VDD
- mic 2 VDD, L/R

GND:
- stepper driver −
- servo brown
- screen GND
- left eye GND
- right eye GND
- compass GND
- mic 1 GND, L/R
- mic 2 GND
- left amp GND
- right amp GND

On the ESP32-C3 (its own 5V, 3.3V and GND pins):
- 5V: all 3 radars (about 0.5 A together: if the ESP32 resets, feed them from the 5V rail)
- 3.3V: DHT11 +
- GND: front radar GND (both GND pins), right and left radar GND, DHT11 −, buttons 1–3

## Run

```
sudo .venv/bin/python src/manual_control.py
sudo .venv/bin/python src/system_monitor.py
sudo .venv/bin/python src/screen_mirror.py --install   # HDMI picture on the screen, at boot
sudo .venv/bin/python src/touch_calibrate.py           # once, after wiring the touch
.venv/bin/python src/play_song.py                      # speakers and mics, without sudo
```
