"""The 3.5" TFT module: screen.py for the ILI9488 display, touch.py for its XPT2046
touch controller, sdcard.py for its SD card slot.

All three share SPI3 (spi.py). sharing.py makes programs take turns: on the screen
(the mirror in screen_mirror.py steps aside for other programs) and on the SPI wires.
"""

from .screen import DummyScreen, Screen, add_screen_arguments, screen_from_args
from .sdcard import SDCard, SDCardError
from .sharing import ScreenBusy, ScreenLock
from .touch import Touch, add_touch_arguments, touch_from_args

__all__ = ["DummyScreen", "SDCard", "SDCardError", "Screen", "ScreenBusy", "ScreenLock",
           "Touch", "add_screen_arguments", "add_touch_arguments", "screen_from_args",
           "touch_from_args"]
