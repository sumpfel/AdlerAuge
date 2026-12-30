"""Asks a sensor something through the ESP32-C3 and waits for the reply."""

import os
import select
import time

from .link import PacketReader, packet
from .port import open_port

TRIES = 5
TIMEOUT = 0.4  # seconds per try


class Connection:
    def __init__(self, port: str):
        self._fd = open_port(port)
        self._packets = PacketReader()

    def ask(self, sensor: int, frame: bytes, head: bytes, size: int) -> bytes:
        """Sends `frame`; returns the `size` bytes that follow `head` in the reply."""
        received = b""
        for _ in range(TRIES):  # the sensors do not answer every time
            os.write(self._fd, packet(sensor, frame))
            end = time.monotonic() + TIMEOUT
            while (left := end - time.monotonic()) > 0:
                if not select.select([self._fd], [], [], left)[0]:
                    break
                for i, data in self._packets.feed(os.read(self._fd, 4096)):
                    if i == sensor:
                        received += data
                at = received.find(head) + len(head)
                if at >= len(head) and len(received) >= at + size:
                    return received[at : at + size]
        raise TimeoutError("no reply from the sensor")
