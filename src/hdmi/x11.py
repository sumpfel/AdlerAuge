"""The X desktop on HDMI: find the running X server, take screenshots, and move and
click its mouse pointer (with the XTEST extension, as if a real mouse did it)."""

import ctypes
import os
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageGrab

X_SERVERS = ("Xorg", "X")
DISPLAY_MANAGERS = ("lightdm", "gdm3", "gdm", "sddm", "lxdm", "xdm")


@dataclass(frozen=True)
class XServer:
    display: str      # e.g. ":0"
    auth: str | None  # its -auth file, so root may connect
    vt: int | None    # the console it runs on, e.g. 7

    def allow(self) -> None:
        """Let the next connection from this process in."""
        if self.auth:
            os.environ["XAUTHORITY"] = self.auth


def find_x_server() -> tuple[XServer | None, bool]:
    """The running desktop (X server) from its command line, and whether a display
    manager (e.g. lightdm) runs, which starts or restarts the desktop."""
    server, manager = None, False
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            args = [a.decode(errors="replace")
                    for a in (proc / "cmdline").read_bytes().split(b"\0") if a]
        except OSError:
            continue
        name = Path(args[0]).name if args else ""
        manager = manager or name in DISPLAY_MANAGERS
        if server is None and name in X_SERVERS:
            display = next((a for a in args[1:] if re.fullmatch(r":\d+", a)), ":0")
            auth = args[args.index("-auth") + 1] if "-auth" in args[:-1] else None
            vt = next((int(a[2:]) for a in args if re.fullmatch(r"vt\d+", a)), None)
            server = XServer(display, auth, vt)
    return server, manager


def grab_desktop(server: XServer) -> Image.Image:
    server.allow()
    return ImageGrab.grab(xdisplay=server.display)


class XPointer:
    """The desktop's mouse pointer."""

    def __init__(self, server: XServer):
        server.allow()
        self._x11 = ctypes.CDLL("libX11.so.6")
        self._xtst = ctypes.CDLL("libXtst.so.6")
        self._x11.XOpenDisplay.restype = ctypes.c_void_p
        self._x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self._x11.XFlush.argtypes = [ctypes.c_void_p]
        self._x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self._xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                                    ctypes.c_int, ctypes.c_ulong]
        self._xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int,
                                                    ctypes.c_ulong]
        self._display = self._x11.XOpenDisplay(server.display.encode())
        if not self._display:
            raise OSError(f"cannot connect to the desktop {server.display}")
        self.server = server

    def move(self, x: int, y: int) -> None:
        self._xtst.XTestFakeMotionEvent(self._display, -1, x, y, 0)  # -1: current screen
        self._x11.XFlush(self._display)

    def button(self, pressed: bool) -> None:
        """Press or release the left mouse button."""
        self._xtst.XTestFakeButtonEvent(self._display, 1, int(pressed), 0)
        self._x11.XFlush(self._display)

    def close(self) -> None:
        if self._display:
            self._x11.XCloseDisplay(self._display)
            self._display = None
