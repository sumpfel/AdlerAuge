"""The text console on HDMI: which console is shown, and a screenshot of it."""

import errno
import fcntl
import struct
from pathlib import Path

from PIL import Image

FBIOGET_VSCREENINFO = 0x4600


def active_console() -> int | None:
    """Number of the console on HDMI right now, e.g. 7 for tty7 (the desktop)."""
    try:
        return int(Path("/sys/class/tty/tty0/active").read_text().strip().removeprefix("tty"))
    except (OSError, ValueError):
        return None


def grab_framebuffer(device: str = "/dev/fb0") -> Image.Image:
    """The text console, as it is on HDMI."""
    with open(device, "rb") as fb:
        info = fcntl.ioctl(fb, FBIOGET_VSCREENINFO, bytes(160))
        width, height, _, _, _, y_offset, bits = struct.unpack_from("7I", info)
        stride = int(Path(f"/sys/class/graphics/{Path(device).name}/stride").read_text())
        fb.seek(y_offset * stride)
        data = fb.read(height * stride)
    if bits == 32:
        return Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", stride, 1)
    if bits == 16:
        return Image.frombuffer("RGB", (width, height), data, "raw", "BGR;16", stride, 1)
    raise OSError(errno.EINVAL, f"{device}: {bits} bits per pixel are not supported")
