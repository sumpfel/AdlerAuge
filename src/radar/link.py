"""Packets from and to the ESP32-C3 (firmware: serial-sensors, src/link).

A5 5A | sensor | length | raw sensor bytes | sum of sensor, length and bytes (u8)
"""

SYNC = b"\xa5\x5a"
MAX_LENGTH = 128  # longer means corrupt


def packet(sensor: int, data: bytes) -> bytes:
    body = bytes([sensor, len(data)]) + data
    return SYNC + body + bytes([sum(body) & 0xFF])


class PacketReader:
    """Feed raw bytes; get (sensor, bytes) per complete packet."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        buf = self._buf
        buf += data
        packets = []
        while True:
            i = buf.find(SYNC)
            if i < 0:
                del buf[:-1]  # keep a sync split across reads
                return packets
            del buf[:i]
            if len(buf) < 4:
                return packets
            end = buf[3] + 5
            if buf[3] <= MAX_LENGTH and len(buf) < end:
                return packets
            if buf[3] > MAX_LENGTH or sum(buf[2 : end - 1]) & 0xFF != buf[end - 1]:
                del buf[:1]  # not a packet: resync
                continue
            packets.append((buf[2], bytes(buf[4 : end - 1])))
            del buf[:end]
