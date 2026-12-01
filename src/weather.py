"""Weather: DHT11 temperature and humidity sensor on one GPIO pin.

How the DHT11 talks: the Orange Pi pulls the data line low for 20 ms to ask for a
measurement. The sensor answers with 40 bits, each a ~50 us low pulse followed by a
high pulse: ~27 us high means 0, ~70 us high means 1. The 5 bytes are humidity,
humidity decimal, temperature, temperature decimal, checksum.

This kernel has no DHT11 driver, so the pulses are timed here by reading the pin as
fast as Python can, every ~2.5 us. A reading holds a fast CPU core for ~26 ms.
Now and then a reading comes out garbled. The checksum catches that, and the next
reading usually works again.

Wiring: doc/wiring.md
"""

import contextlib
import gc
import os
import time
from dataclasses import dataclass
from pathlib import Path

from pins import GpioPin

START_SIGNAL_S = 0.020     # the Pi pulls the line low this long to ask for data (>= 18 ms)
LISTEN_S = 0.006           # the sensor's answer takes at most ~5 ms
ONE_BIT_NS = 48_000        # high pulses longer than this are 1 bits (0: ~27 us, 1: ~70 us)
MIN_INTERVAL_S = 1.0       # the DHT11 measures at most once per second


class SensorError(Exception):
    """A reading failed. The next one usually works again."""


@dataclass(frozen=True)
class Reading:
    temperature_c: float
    humidity_pct: float
    time: float  # time.monotonic() of the measurement


class DHT11:
    """DHT11 on one header pin. Each read() measures once."""

    def __init__(self, pin: int | str):
        self.pin = GpioPin(pin, open_drain=True)
        self.label = f"DHT11 on {self.pin.label}"
        self._fast_cpus = fastest_cpus()
        self._last_start = None

    def read(self) -> Reading:
        """Measure now (waits if the last measurement was less than 1 s ago).

        Raises SensorError if the sensor does not answer or the answer is garbled.
        """
        if self._last_start is not None:
            wait = self._last_start + MIN_INTERVAL_S - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        self._last_start = time.monotonic()
        with undisturbed(self._fast_cpus):
            self.pin.write(False)
            busy_wait(START_SIGNAL_S)  # sleeping instead would let the CPU slow down
            self.pin.write(True)
            edges = self._record_edges()
        return decode(edges, self._last_start)

    def close(self) -> None:
        self.pin.close()

    def _record_edges(self) -> list[int]:
        """Watch the line for LISTEN_S. Returns the time (ns) of every level change."""
        read, clock = self.pin.read, time.perf_counter_ns
        edges = []
        level = True  # the released line is high
        now = clock()
        end = now + round(LISTEN_S * 1e9)
        while now < end:
            if read() != level:
                level = not level
                edges.append(now)
            now = clock()
        return edges


class DummyDHT11:
    """Stands in for the DHT11 when there is no hardware."""

    label = "dummy DHT11"

    def read(self) -> Reading:
        return Reading(temperature_c=21.0, humidity_pct=45.0, time=time.monotonic())

    def close(self) -> None:
        pass


def decode(edges: list[int], when: float) -> Reading:
    """Times of the level changes (the line starts high) -> Reading."""
    # Falls and rises alternate, starting with a fall: rises are edges 1, 3, 5, ...
    highs = [fall - rise for rise, fall in zip(edges[1::2], edges[2::2])]
    if not highs:
        raise SensorError("no answer (check the wiring)")
    if len(highs) < 40:
        raise SensorError(f"incomplete answer ({len(highs)} of 40 bits)")

    # The last 40 high pulses are the data. Before them there may be the sensor's
    # "I am answering" pulse, unless it was missed, which does no harm.
    bits = 0
    for high in highs[-40:]:
        bits = bits << 1 | (high > ONE_BIT_NS)
    data = bits.to_bytes(5, "big")
    if sum(data[:4]) & 0xFF != data[4]:
        raise SensorError("garbled answer (bad checksum)")

    humidity = data[0] + data[1] / 10
    temperature = data[2] + (data[3] & 0x7F) / 10
    if data[3] & 0x80:  # newer DHT11 also measure below 0 C
        temperature = -temperature
    if humidity > 100:
        raise SensorError(f"impossible humidity {humidity} %")
    return Reading(temperature_c=temperature, humidity_pct=humidity, time=when)


# ------------------------------------------------------- precise timing in Python


def fastest_cpus() -> set[int]:
    """The CPU cores with the most capacity: on the Zero 3W the two Cortex-A76.

    Its small Cortex-A55 cores read a pin only every ~18 us, too slow for the DHT11.
    """
    cpus = os.sched_getaffinity(0)

    def capacity(cpu: int) -> int:
        try:
            return int(Path(f"/sys/devices/system/cpu/cpu{cpu}/cpu_capacity").read_text())
        except (OSError, ValueError):
            return 0  # no such info (e.g. on a PC): all cores count the same

    best = max(capacity(cpu) for cpu in cpus)
    return {cpu for cpu in cpus if capacity(cpu) == best}


@contextlib.contextmanager
def undisturbed(cpus: set[int]):
    """Run the block on one of `cpus`, at real-time priority, with no garbage
    collection, and restore all three afterwards.

    Real-time priority needs root and is skipped without it. It keeps other programs
    from interrupting the block for more than a few microseconds.
    """
    old_cpus = os.sched_getaffinity(0)
    old_policy, old_param = os.sched_getscheduler(0), os.sched_getparam(0)
    gc_was_enabled = gc.isenabled()
    os.sched_setaffinity(0, cpus)
    with contextlib.suppress(PermissionError):
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(50))
    gc.disable()
    try:
        yield
    finally:
        if gc_was_enabled:
            gc.enable()
        os.sched_setscheduler(0, old_policy, old_param)
        os.sched_setaffinity(0, old_cpus)


def busy_wait(seconds: float) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass
