"""What is on HDMI: the X desktop (x11.py) or the text console (console.py)."""

from .console import active_console, grab_framebuffer
from .x11 import XPointer, XServer, find_x_server, grab_desktop

__all__ = ["XPointer", "XServer", "active_console", "find_x_server", "grab_desktop",
           "grab_framebuffer"]
