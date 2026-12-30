"""Keeps the newest targets of all sensors, read by a background thread."""

import math
import os
import select
import threading
import time
from collections import deque

from .port import PORT, open_port
from .sensors import SENSORS, RadarReader

FRESH_S = 0.5    # older targets are not shown
RETRY_S = 1.0    # how often to look for the ESP32-C3 while it is gone


class Tracker:
    def __init__(self, port: str = PORT):
        self._port = port
        self._lock = threading.Lock()
        self._targets = {i: [] for i in SENSORS}
        self._times = {i: deque(maxlen=100) for i in SENSORS}  # of the last frames
        self._error: str | None = "starting"

    def start(self) -> None:
        threading.Thread(target=self._run, name="radar", daemon=True).start()

    def state(self) -> dict:
        """Sensors with their frames per second, and targets, the nearest first.
        angle: degrees from straight ahead, positive to the right. age: seconds."""
        now = time.monotonic()
        sensors, targets = [], []
        with self._lock:
            for i, sensor in SENSORS.items():
                times = self._times[i]
                hz = sum(now - t < 1 for t in times)
                sensors.append({"name": sensor.name, "yaw": sensor.yaw, "hz": hz})
                if times and now - times[-1] < FRESH_S:
                    targets += [{"sensor": sensor.name, "x": round(x, 3), "y": round(y, 3),
                                 "distance": round(math.hypot(x, y), 2),
                                 "angle": round(math.degrees(math.atan2(x, y)), 1),
                                 "age": round(now - times[-1], 3)}
                                for x, y in self._targets[i]]
            error = self._error
        targets.sort(key=lambda t: t["distance"])
        return {"error": error, "sensors": sensors, "targets": targets}

    def _run(self) -> None:
        while True:
            try:
                self._read()
            except OSError as exc:  # unplugged, or used by another program
                with self._lock:
                    self._error = f"{self._port}: {exc.strerror}"
            time.sleep(RETRY_S)

    def _read(self) -> None:
        fd = open_port(self._port)
        try:
            with self._lock:
                self._error = None
            reader = RadarReader()
            while True:
                select.select([fd], [], [])
                data = os.read(fd, 4096)
                if not data:
                    raise OSError(0, "unplugged")
                frames, now = reader.feed(data), time.monotonic()
                with self._lock:
                    for i, targets in frames:
                        self._targets[i] = targets
                        self._times[i].append(now)
        finally:
            os.close(fd)
