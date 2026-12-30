"""HLK-LD2460 report frames.

F4 F3 F2 F1 | 04 | length u16 LE (whole frame) | n x (x i16, y i16 LE, 0.1 m) | F8 F7 F6 F5

Commands and replies: FD FC FB FA | function | length u16 LE (whole frame) | data | 04 03 02 01
"""

import struct

HEADER = b"\xf4\xf3\xf2\xf1"
TAIL = b"\xf8\xf7\xf6\xf5"
FUNC_REPORT = 0x04
OVERHEAD = 11  # header + function + length + tail
MAX_FRAME = OVERHEAD + 16 * 4  # the sensor tracks 5 targets; longer means corrupt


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
            if len(buf) < 7:
                return frames
            length = int.from_bytes(buf[5:7], "little")
            if buf[4] != FUNC_REPORT or not OVERHEAD <= length <= MAX_FRAME or (length - OVERHEAD) % 4:
                del buf[:1]  # not a report frame: resync on the next header
                continue
            if len(buf) < length:
                return frames
            if buf[length - 4 : length] != TAIL:
                del buf[:1]
                continue
            body = bytes(buf[7 : length - 4])
            del buf[:length]
            frames.append([(x / 10, y / 10) for x, y in struct.iter_unpack("<hh", body)])


GET_MOUNT, SET_MOUNT = 0x0A, 0x09
GET_AREA, SET_AREA = 0x12, 0x11
WALL = 1


def _command(function: int, data: bytes = b"\x01") -> bytes:
    length = (OVERHEAD + len(data)).to_bytes(2, "little")
    return b"\xfd\xfc\xfb\xfa" + bytes([function]) + length + data + b"\x04\x03\x02\x01"


def _request(ask, function: int, data: bytes = b"\x01") -> bytes:
    size = {GET_AREA: 5}.get(function, 1)
    head = _command(function, bytes(size))[:7]
    return ask(_command(function, data), head, size)


def get_area(ask) -> tuple[float, float]:
    """(range in m, half angle in degrees)"""
    metres, start, end = struct.unpack("<Bhh", _request(ask, GET_AREA))
    return metres / 10, max(-start, end) / 10


def set_area(ask, metres: float, angle: float):
    if _request(ask, GET_MOUNT)[0] != WALL:
        _request(ask, SET_MOUNT, bytes([WALL]))  # ceiling mode has other angles
    tenths = round(angle * 10)
    data = struct.pack("<Bhh", round(metres * 10), -tenths, tenths)
    if _request(ask, SET_AREA, data) != b"\x01":
        raise OSError("the sensor rejected the setting")
