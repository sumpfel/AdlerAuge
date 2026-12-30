"""HLK-LD2450 report frames.

AA FF 03 00 | 3 x (x, y in mm, speed in cm/s, resolution in mm; u16 LE) | 55 CC
x, y and speed: bit 15 set means positive, the other bits are the value.

Commands: FD FC FB FA | length u16 LE (command + value) | command u16 LE | value | 04 03 02 01
Replies: the same with command + 0x100, and a status u16 (0 = ok) before the value.
"""

import math
import struct

HEADER = b"\xaa\xff\x03\x00"
TAIL = b"\x55\xcc"
LENGTH = 30


def _signed(raw: int) -> int:
    return raw & 0x7FFF if raw & 0x8000 else -raw


class FrameReader:
    """Feed raw bytes; get one list of (x, y) targets in metres per complete frame."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[list[tuple[float, float]]]:
        buf = self._buf
        buf += data
        frames = []
        while True:
            i = buf.find(HEADER)
            if i < 0:
                del buf[: -(len(HEADER) - 1)]  # keep a header split across reads
                return frames
            del buf[:i]
            if len(buf) < LENGTH:
                return frames
            if buf[LENGTH - 2 : LENGTH] != TAIL:
                del buf[:1]
                continue
            slots = struct.iter_unpack("<4H", bytes(buf[4 : LENGTH - 2]))
            del buf[:LENGTH]
            # an unused slot is all zero
            frames.append([(_signed(s[0]) / 1000, _signed(s[1]) / 1000) for s in slots if any(s)])


CONFIG_ON, CONFIG_OFF = 0xFF, 0xFE
GET_ZONES, SET_ZONES = 0xC1, 0xC2
ZONES_OFF, ZONES_ONLY = 0, 1  # report everywhere, only inside the zones
FULL_AREA = (6.0, 60.0)


def _request(ask, command: int, value: bytes = b"", size: int = 0) -> bytes:
    head, tail = b"\xfd\xfc\xfb\xfa", b"\x04\x03\x02\x01"
    frame = head + struct.pack("<HH", 2 + len(value), command) + value + tail
    reply = ask(frame, head + struct.pack("<HH", 4 + size, command | 0x100), 2 + size)
    if reply[:2] != b"\0\0":
        raise OSError("the sensor rejected the setting")
    return reply[2:]


def _configure(ask, *request) -> bytes:
    _request(ask, CONFIG_ON, b"\x01\x00", 4)
    try:
        return _request(ask, *request)
    finally:
        _request(ask, CONFIG_OFF)  # until then the sensor reports no targets


def get_area(ask) -> tuple[float, float]:
    """(range in m, half angle in degrees)"""
    mode, *zones = struct.unpack("<H12h", _configure(ask, GET_ZONES, b"", 26))
    if mode != ZONES_ONLY:
        return FULL_AREA
    x, y = max(map(abs, zones[0::2])), max(zones[1::2])
    return y / 1000, math.degrees(math.atan2(x, y))


def set_area(ask, metres: float, angle: float):
    """The sensor knows only rectangles: 3 of them, each wider, stand in for the cone."""
    zones = [0] * 12
    limited = (metres, angle) != FULL_AREA
    if limited:
        step = metres * 1000 / 3
        for i in range(3):
            y = (i + 1) * step
            x = round(y * math.tan(math.radians(angle)))
            zones[4 * i : 4 * i + 4] = -x, round(i * step), x, round(y)
    _configure(ask, SET_ZONES, struct.pack("<H12h", ZONES_ONLY if limited else ZONES_OFF, *zones))
