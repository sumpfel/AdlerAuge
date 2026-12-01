# Wiring

## Stepper (28BYJ-48)

Plug the motor's white plug into the driver board, then:

| Driver board | Orange Pi pin |
|---|---|
| IN1 | 11 |
| IN2 | 12 |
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

## Notes

- Power the DHT11 from 3.3V, not 5V: with 5V its DATA line puts 5V on pin 22.
- A bare DHT11 with 4 legs (no small board) needs a 10 kΩ resistor between VCC and DATA.

- If the Pi reboots when the motors move, power the motors from a separate 5V supply and
  connect its GND to an Orange Pi GND pin.
- Pin 7 needs `overlays=pwm0` in `/boot/orangepiEnv.txt`. That is already set on this Pi.

## Run

```
sudo .venv/bin/python src/manual_control.py
```
