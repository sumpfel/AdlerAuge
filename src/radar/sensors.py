"""The 3 mounted sensors and their targets in one common frame: x right, y forward, in
metres from the turning axis. The sensors sit on the turning plate, so forward is where the
figure looks."""

import math
from dataclasses import dataclass
from types import ModuleType

from . import ld2450, ld2460
from .link import PacketReader


@dataclass(frozen=True)
class Sensor:
    name: str
    model: ModuleType
    yaw: float  # degrees clockwise from forward
    x: float    # place on the plate
    y: float
    upside_down: bool = False

    def to_common(self, x: float, y: float) -> tuple[float, float]:
        if self.upside_down:
            x = -x
        sin, cos = math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))
        return self.x + x * cos + y * sin, self.y + y * cos - x * sin


# Key: sensor number in the packets of the ESP32-C3
SENSORS = {
    0: Sensor("front", ld2460, 0, -0.054, 0.039),
    1: Sensor("right", ld2450, 120, 0.079, -0.020, upside_down=True),
    2: Sensor("left", ld2450, -120, -0.079, -0.020),
}


class RadarReader:
    """Feed raw USB bytes; get (sensor number, [(x, y), ...]) per frame, in metres."""

    def __init__(self):
        self._packets = PacketReader()
        self._readers = {i: s.model.FrameReader() for i, s in SENSORS.items()}

    def feed(self, data: bytes) -> list[tuple[int, list[tuple[float, float]]]]:
        frames = []
        for i, raw in self._packets.feed(data):
            if i in SENSORS:
                for targets in self._readers[i].feed(raw):
                    frames.append((i, [SENSORS[i].to_common(x, y) for x, y in targets]))
        return frames
