"""Test the I2S speakers and mics: plays a song through PulseAudio.

    .venv/bin/python src/play_song.py              # built-in song (Ode to Joy)
    .venv/bin/python src/play_song.py song.mp3     # your own file (wav, mp3, ogg, flac)
    .venv/bin/python src/play_song.py --sides      # a tone on the left, then on the right
    .venv/bin/python src/play_song.py --mics       # record 5 s and play it back

Run it without sudo: the sound server belongs to the logged-in user.
"""

import argparse
import math
import os
import subprocess
import sys
import tempfile
from array import array
from pathlib import Path

RATE = 48000
BEAT = 0.42  # seconds

NOTES = {"G2": 98.00, "C3": 130.81, "G3": 196.00, "C4": 261.63, "D4": 293.66,
         "E4": 329.63, "F4": 349.23, "G4": 392.00}

# (note, beats). Beethoven, Ode to Joy.
_START = [("E4", 1), ("E4", 1), ("F4", 1), ("G4", 1), ("G4", 1), ("F4", 1), ("E4", 1), ("D4", 1),
          ("C4", 1), ("C4", 1), ("D4", 1), ("E4", 1)]
MELODY = (_START + [("E4", 1.5), ("D4", 0.5), ("D4", 2)]
          + _START + [("D4", 1.5), ("C4", 0.5), ("C4", 2)])
_BASS = [("C3", 2), ("G3", 2), ("G2", 2), ("G3", 2), ("C3", 2), ("G3", 2)]
BASS = _BASS + [("G2", 2), ("G3", 2)] + _BASS + [("G2", 2), ("C3", 2)]


def tone(freq: float, seconds: float, decay: float = 2.5) -> list[float]:
    """One plucked note, -1..1, with short fades so that it doesn't click."""
    count = int(seconds * RATE)
    fade = int(0.01 * RATE)
    step = 2 * math.pi * freq / RATE
    return [
        (math.sin(step * i) + 0.4 * math.sin(2 * step * i) + 0.2 * math.sin(3 * step * i)) / 1.6
        * math.exp(-decay * i / RATE) * min(1.0, i / fade, (count - i) / fade)
        for i in range(count)
    ]


def voice(notes: list[tuple[str, float]]) -> list[float]:
    samples: list[float] = []
    for name, beats in notes:
        samples += tone(NOTES[name], beats * BEAT)
    return samples


def stereo(left: list[float], right: list[float]) -> bytes:
    data = array("h", bytes(4 * min(len(left), len(right))))
    data[0::2] = array("h", (int(32767 * s) for s in left[:len(data) // 2]))
    data[1::2] = array("h", (int(32767 * s) for s in right[:len(data) // 2]))
    return data.tobytes()


def song() -> bytes:
    """The melody is louder on the left, the bass is louder on the right."""
    melody, bass = voice(MELODY), voice(BASS)
    return stereo([0.6 * m + 0.3 * b for m, b in zip(melody, bass)],
                  [0.3 * m + 0.6 * b for m, b in zip(melody, bass)])


def play(data: bytes, args: argparse.Namespace) -> None:
    subprocess.run(["pacat", "--playback", f"--device={args.output}", "--format=s16le",
                    f"--rate={RATE}", "--channels=2", f"--volume={args.pulse_volume}"],
                   input=data, check=True)


def play_file(path: Path, args: argparse.Namespace) -> None:
    subprocess.run(["paplay", f"--device={args.output}", f"--volume={args.pulse_volume}",
                    str(path)], check=True)


def test_sides(args: argparse.Namespace) -> None:
    sound = tone(440, 1.5, decay=0)
    silence = [0.0] * len(sound)
    print("left ...")
    play(stereo(sound, silence), args)
    print("right ...")
    play(stereo(silence, sound), args)


def test_mics(args: argparse.Namespace) -> None:
    seconds = 5
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "mics.wav"
        print(f"Recording {seconds} s, say something ...")
        # timeout ends parecord with SIGINT, so that it finishes the file; 124 = time is up
        result = subprocess.run(
            ["timeout", "--signal=INT", str(seconds), "parecord", f"--device={args.input}",
             "--format=s32le", f"--rate={RATE}", "--channels=2", str(path)])
        if result.returncode not in (0, 124):
            sys.exit("Recording failed.")
        print("Playing it back ...")
        play_file(path, args)


def check_device(kind: str, name: str) -> None:
    result = subprocess.run(["pactl", "list", "short", kind], capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"PulseAudio does not answer: {result.stderr.strip()}")
    names = [line.split("\t")[1] for line in result.stdout.splitlines()]
    if name not in names:
        sys.exit(f"No sound device {name!r}. Found: {', '.join(names)}\n"
                 "Is I2S installed (sudo i2s/install.sh, then reboot)?")


def main() -> None:
    parser = argparse.ArgumentParser(description="Test the I2S speakers and mics.")
    parser.add_argument("file", nargs="?", type=Path, help="sound file (default: built-in song)")
    test = parser.add_mutually_exclusive_group()
    test.add_argument("--sides", action="store_true", help="tone on the left, then on the right")
    test.add_argument("--mics", action="store_true", help="record 5 s, then play it back")
    parser.add_argument("--volume", type=int, default=50, help="0-100 (default: 50)")
    parser.add_argument("--output", default="i2s-speakers", help="PulseAudio sink")
    parser.add_argument("--input", default="i2s-mics", help="PulseAudio source")
    args = parser.parse_args()

    if os.geteuid() == 0:
        sys.exit("Run this without sudo: the sound server belongs to the logged-in user.")
    if not 0 <= args.volume <= 100:
        parser.error("--volume must be 0-100")
    if args.file and (args.sides or args.mics):
        parser.error("give a file or --sides/--mics, not both")
    if args.file and not args.file.is_file():
        parser.error(f"{args.file} not found")
    args.pulse_volume = args.volume * 65536 // 100

    check_device("sinks", args.output)
    if args.mics:
        check_device("sources", args.input)
        test_mics(args)
    elif args.sides:
        test_sides(args)
    elif args.file:
        print(f"Playing {args.file} (Ctrl+C stops) ...")
        play_file(args.file, args)
    else:
        print("Playing Ode to Joy (Ctrl+C stops) ...")
        play(song(), args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except subprocess.CalledProcessError as error:
        sys.exit(f"{error.cmd[0]} failed (exit code {error.returncode}).")
