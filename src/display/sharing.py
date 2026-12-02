"""Sharing the screen and its SPI wires between programs.

Both are file locks (flock) in /run/lock, so a program that crashes frees them at once.

Screen lock: one program draws at a time. A program that wants the screen first takes
the "want" lock. The mirror (screen_mirror.py) checks it between frames, steps aside,
and waits until that program is done.

Bus lock: the display and the SD card share the SPI wires. Each holds the bus lock
while it talks, so their data never mixes.
"""

import contextlib
import fcntl
import os
import time

LOCK_DIR = "/run/lock"
SCREEN_LOCK = f"{LOCK_DIR}/adlerauge-screen.lock"
WANT_LOCK = f"{LOCK_DIR}/adlerauge-screen.want"
BUS_LOCK = f"{LOCK_DIR}/adlerauge-spi3.lock"


class ScreenBusy(Exception):
    """Another program is drawing on the screen."""


def _open(path: str) -> int:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    with contextlib.suppress(OSError):
        os.fchmod(fd, 0o666)  # the umask may have taken away write access for others
    return fd


def _try_lock(fd: int, mode: int) -> bool:
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


class ScreenLock:
    """The right to draw on the screen."""

    def __init__(self, name: str):
        self.name = name
        self.held = False
        self._fd = _open(SCREEN_LOCK)
        self._want = _open(WANT_LOCK)

    def acquire(self, timeout_s: float) -> None:
        """Take the screen. The mirror steps aside, any other program is waited for
        up to timeout_s, then ScreenBusy is raised."""
        deadline = time.monotonic() + timeout_s
        while not _try_lock(self._want, fcntl.LOCK_EX):  # another program waits too
            self._wait_a_bit(deadline)
        try:
            while not _try_lock(self._fd, fcntl.LOCK_EX):
                self._wait_a_bit(deadline)
        finally:
            fcntl.flock(self._want, fcntl.LOCK_UN)
        self._mark_held()

    def wait(self, on_wait=None) -> None:
        """Take the screen once no program uses it, however long that takes (mirror).
        If it has to wait, it calls on_wait(holder) first."""
        if not _try_lock(self._fd, fcntl.LOCK_EX):
            if on_wait is not None:
                on_wait(self.holder())
            fcntl.flock(self._fd, fcntl.LOCK_EX)
        self._mark_held()

    def wanted(self) -> bool:
        """True if another program waits for the screen (mirror)."""
        if _try_lock(self._want, fcntl.LOCK_SH):
            fcntl.flock(self._want, fcntl.LOCK_UN)
            return False
        return True

    def hand_over(self) -> None:
        """Release the screen and wait until the waiting program has it (mirror)."""
        self.release()
        fcntl.flock(self._want, fcntl.LOCK_SH)  # granted once the other one is done waiting
        fcntl.flock(self._want, fcntl.LOCK_UN)

    def release(self) -> None:
        if self.held:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            self.held = False

    def close(self) -> None:
        self.release()
        os.close(self._fd)
        os.close(self._want)

    def holder(self) -> str:
        """Who has the screen, e.g. "system_monitor (pid 1234)"."""
        return os.pread(self._fd, 200, 0).decode(errors="replace").strip() or "another program"

    def _mark_held(self) -> None:
        self.held = True
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, f"{self.name} (pid {os.getpid()})".encode(), 0)

    def _wait_a_bit(self, deadline: float) -> None:
        if time.monotonic() > deadline:
            raise ScreenBusy(f"the screen is used by {self.holder()}")
        time.sleep(0.02)


class BusLock:
    """`with bus:` = the SPI wires belong to this program until the block ends."""

    def __init__(self):
        self._fd = _open(BUS_LOCK)

    def __enter__(self):
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc) -> None:
        fcntl.flock(self._fd, fcntl.LOCK_UN)

    def close(self) -> None:
        os.close(self._fd)
