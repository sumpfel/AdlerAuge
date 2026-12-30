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
- screen: 3.5" TFT KMRTM35018-SPI (ILI9488, 480x320) with touch (XPT2046) and SD card slot
- planned: 2 round eye displays (GC9A01), I2C compass, 2 I2S mics, 2 I2S speaker amps
  (stereo), and on an ESP32-C3 Super Mini (USB): 3 radars (LD2460, 2x LD2450),
  3 buttons

Wiring: [doc/wiring.md](doc/wiring.md)

## Manual control

Turn and tilt the camera with the arrow keys (or WASD). Left/Right starts turning without
end, Space stops, +/- changes the speed:

```
sudo .venv/bin/python src/manual_control.py           # on the Orange Pi
.venv/bin/python src/manual_control.py --dummy        # anywhere, no hardware
.venv/bin/python src/manual_control.py --help         # all options
```

## Screen

```
sudo .venv/bin/python src/system_monitor.py            # CPU, RAM, SD card, GPU, heat
.venv/bin/python src/system_monitor.py --dummy         # anywhere: writes the picture to a PNG
sudo .venv/bin/python src/screen_mirror.py --install   # show the HDMI picture, starts at boot
sudo .venv/bin/python src/screen_mirror.py --uninstall
sudo .venv/bin/python src/touch_calibrate.py           # calibrate the touch, then draw on it
```

The mirror steps aside while another program uses the screen and comes back after it.
On the desktop the touch works as mouse: tap to click, drag to drag.

## Radar

```
sudo .venv/bin/python src/radar_web.py --install      # website, starts at boot (--uninstall)
sudo .venv/bin/python src/follow_person.py            # follow whoever is in front, else the nearest
.venv/bin/python src/follow_person.py --dummy         # only say what it would do
.venv/bin/python src/radar_config.py                  # range and angle of each radar (--help)
```

Website: `http://<address of the Orange Pi>:8080`, open to everyone in the same network.

## Sound

The I2S amps and mics are a normal sound card (`I2S-Speakers`, `I2S-Mics`) for all programs.

```
sudo i2s/install.sh                             # once on the Orange Pi, then reboot
.venv/bin/python src/play_song.py               # built-in song, without sudo
.venv/bin/python src/play_song.py song.mp3      # your own file, --volume 0-100
.venv/bin/python src/play_song.py --sides       # left speaker, then right speaker
.venv/bin/python src/play_song.py --mics        # record 5 s and play it back
pactl set-default-sink HDMI-Playback            # sound on HDMI, back with i2s-speakers
```

`sudo i2s/install.sh --uninstall` removes it again.

## Code

```
src/
├── manual_control.py   keyboard control (run this)
├── system_monitor.py   system state on the screen (run this)
├── screen_mirror.py    HDMI picture on the screen (run this, or as a service)
├── radar_web.py        website that shows what the radars see (run this, or as a service)
├── follow_person.py    turn to a person (run this)
├── radar_config.py     range and angle of the radars (run this)
├── touch_calibrate.py  calibrate and try the touch (run this)
├── play_song.py        test the speakers and mics (run this, without sudo)
├── pins/               Orange Pi pins: gpio.py, pwm.py, dummy.py (no hardware)
├── motors/             stepper.py (pan) and servo.py (tilt)
├── display/            screen.py (ILI9488), touch.py (XPT2046), sdcard.py (SD card), spi.py, sharing.py
├── radar/              radars on the ESP32-C3: frames, mounting, website page
├── hdmi/               x11.py (desktop: screenshot, mouse), console.py (text console)
└── sysinfo/            stats.py: CPU, RAM, storage, temperatures, GPU, fan, network
```

Programs are files in `src/`, libraries are folders (packages).

The bird tracker can import `motors` and `display` the same way `manual_control.py` does.
