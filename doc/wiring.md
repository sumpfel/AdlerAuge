# Wiring

## Overview (40-pin header)

| Used for | Pin | Pin | Used for |
|---|---|---|---|
| 3.3V: screen | 1 | 2 | 5V: stepper, amp |
| **free** (I2C SDA) | 3 | 4 | 5V: servo |
| **free** (I2C SCL) | 5 | 6 | GND: free |
| servo signal | 7 | 8 | console TX (leave free) |
| GND: servo | 9 | 10 | console RX (leave free) |
| stepper IN1 | 11 | 12 | I2S BCLK: mics + amp |
| stepper IN3 | 13 | 14 | GND: stepper |
| stepper IN4 | 15 | 16 | SD_CS |
| 3.3V: DHT11, mics | 17 | 18 | (avoid, high at boot) |
| SPI MOSI | 19 | 20 | GND: DHT11 |
| SPI MISO | 21 | 22 | DHT11 DATA |
| SPI SCK | 23 | 24 | screen CS |
| GND: screen | 25 | 26 | SPI CS1 (taken) |
| **free** | 27 | 28 | **free** |
| screen DC | 29 | 30 | GND: mics |
| screen RESET | 31 | 32 | stepper IN2 |
| screen LED | 33 | 34 | GND: amp |
| I2S LRCK: mics + amp | 35 | 36 | touch T_IRQ |
| touch T_CS | 37 | 38 | I2S DIN: mics |
| GND: free | 39 | 40 | I2S DOUT: amp |

Free: 3, 5, 27, 28.

## Stepper (28BYJ-48)

Plug the motor's white plug into the driver board, then:

| Driver board | Orange Pi pin |
|---|---|
| IN1 | 11 |
| IN2 | 32 |
| IN3 | 13 |
| IN4 | 15 |
| + (5V) | 2 |
| − (GND) | 14 |

## Servo (SG90)

| SG90 wire | Orange Pi pin |
|---|---|
| orange (signal) | 7 |
| red (5V) | 4 |
| brown (GND) | 9 |

## Temperature/humidity sensor (DHT11)

| DHT11 | Orange Pi pin |
|---|---|
| + (VCC) | 17 (3.3V) |
| out (DATA) | 22 |
| − (GND) | 20 |

## Screen (3.5" TFT KMRTM35018-SPI, ILI9488)

| Display | Orange Pi pin |
|---|---|
| VCC | 1 (3.3V) |
| GND | 25 |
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

## Microphones (2× I2S, e.g. INMP441)

Both mics share all wires except L/R:

| Mic | Orange Pi pin |
|---|---|
| VDD | 17 (3.3V) |
| GND | 30 |
| SCK | 12 |
| WS | 35 |
| SD | 38 |
| L/R | mic 1: GND (30), mic 2: 3.3V (17) |

## Speaker (I2S amp, e.g. MAX98357A)

| Amp | Orange Pi pin |
|---|---|
| VIN | 2 (5V) |
| GND | 34 |
| BCLK | 12 (together with mic SCK) |
| LRC | 35 (together with mic WS) |
| DIN | 40 |
| SD, GAIN | not connected |

## Notes

- Power the DHT11 from 3.3V, not 5V: with 5V its DATA line puts 5V on pin 22.
- A bare DHT11 with 4 legs (no small board) needs a 10 kΩ resistor between VCC and DATA.
- Leave the display's SDO (MISO) unconnected: it never lets go of the line and would
  disturb the touch and the SD card.
- LED goes through a transistor on the module. If yours has none, put LED on 3.3V and
  start the programs with `--backlight-pin none`.

- If the Pi reboots when the motors move, power the motors from a separate 5V supply and
  connect its GND to an Orange Pi GND pin.
- `/boot/orangepiEnv.txt` needs `overlays=pwm0 spi3-cs0-cs1-spidev` (pin 7 and the screen).
  That is already set on this Pi.
- Mics and speaker don't work yet: I2S0 still needs its own overlay (not written yet).

## Run

```
sudo .venv/bin/python src/manual_control.py
sudo .venv/bin/python src/system_monitor.py
sudo .venv/bin/python src/screen_mirror.py --install   # HDMI picture on the screen, at boot
sudo .venv/bin/python src/touch_calibrate.py           # once, after wiring the touch
```
