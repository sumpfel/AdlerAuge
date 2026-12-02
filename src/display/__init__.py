"""The 3.5" TFT module: screen.py for the ILI9488 display, sdcard.py for its SD card slot.

Both share SPI3. sharing.py makes programs take turns: on the screen (the mirror in
screen_mirror.py steps aside for other programs) and on the SPI wires.
"""

from .screen import DummyScreen, Screen, add_screen_arguments, screen_from_args
from .sdcard import SDCard, SDCardError
from .sharing import ScreenBusy, ScreenLock

__all__ = ["DummyScreen", "SDCard", "SDCardError", "Screen", "ScreenBusy", "ScreenLock",
           "add_screen_arguments", "screen_from_args"]
