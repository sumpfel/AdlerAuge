"""The USB serial port of the ESP32-C3. Only one program can use it at a time."""

import errno
import fcntl
import os
import tty

PORT = "/dev/ttyACM0"


def open_port(path: str) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tty.setraw(fd)
    except BlockingIOError:
        os.close(fd)
        raise OSError(errno.EBUSY, "used by another program (the radar website?)", path) from None
    except BaseException:
        os.close(fd)
        raise
    return fd
