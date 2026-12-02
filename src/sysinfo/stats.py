"""Readings of the Orange Pi itself, all from /proc and /sys: CPU, RAM, storage,
temperatures, GPU, fan, network.

CPU usage and network rates are measured between two calls of update(): the first
call only starts the measurement and leaves them at None.
"""

import fcntl
import os
import re
import socket
import struct
import time
from dataclasses import dataclass
from pathlib import Path

CPU_PARTS = {  # "CPU part" in /proc/cpuinfo -> core name
    0xD03: "A53", 0xD04: "A35", 0xD05: "A55", 0xD07: "A57", 0xD08: "A72", 0xD09: "A73",
    0xD0A: "A75", 0xD0B: "A76", 0xD0D: "A77", 0xD41: "A78", 0xD46: "A510", 0xD47: "A710",
}
THERMAL_NAMES = {"cpub": "CPU big", "cpul": "CPU little", "gpu": "GPU", "npu": "NPU",
                 "ddr": "RAM", "skin": "Board"}
SKIP_INTERFACES = ("lo", "docker", "br-", "veth", "virbr")


@dataclass
class Usage:
    used: int   # bytes
    total: int  # bytes

    @property
    def percent(self) -> float:
        return 100 * self.used / self.total if self.total else 0.0


@dataclass
class Cluster:
    name: str          # e.g. "A55"
    cores: list[int]
    ghz: float | None  # current clock


class SystemStats:
    """Call update(), then read the attributes."""

    def __init__(self, disk_path: str = "/"):
        self.disk_path = disk_path
        self.cpu_percent: float | None = None   # all cores together
        self.core_percent: list[float] = []     # per core
        self.clusters: list[Cluster] = []
        self.load = 0.0                         # 1-minute load average
        self.ram = self.swap = self.disk = Usage(0, 0)
        self.temperatures: dict[str, float] = {}  # name -> degrees C
        self.gpu_percent: float | None = None
        self.gpu_mhz: float | None = None
        self.gpu_driver = False
        self.fan_percent: float | None = None
        self.net_rx = self.net_tx = None        # bytes per second
        self.ip: str | None = None
        self.uptime_s = 0.0
        self._core_names = core_names()
        self._last_cpu: dict[str, tuple[int, int]] = {}
        self._last_net: tuple[float, int, int] | None = None

    def update(self) -> None:
        self._update_cpu()
        self._update_memory()
        self._update_disk()
        self.temperatures = temperatures()
        self._update_gpu()
        self.fan_percent = fan_percent()
        self._update_network()
        self.uptime_s = float(Path("/proc/uptime").read_text().split()[0])
        self.load = os.getloadavg()[0]

    def _update_cpu(self) -> None:
        now = {}
        for line in Path("/proc/stat").read_text().splitlines():
            if not line.startswith("cpu"):
                break
            name, *fields = line.split()
            values = [int(v) for v in fields[:8]]  # user nice system idle iowait irq softirq steal
            now[name] = (sum(values), values[3] + values[4])  # (total, idle)

        def percent(name: str) -> float:
            total, idle = now[name]
            last_total, last_idle = self._last_cpu.get(name, (0, 0))
            dt = total - last_total
            return 100 * (1 - (idle - last_idle) / dt) if dt > 0 else 0.0

        if self._last_cpu:
            self.cpu_percent = percent("cpu")
            self.core_percent = [percent(n) for n in now if n != "cpu" and n in self._last_cpu]
        self._last_cpu = now

        self.clusters = []
        for policy in sorted(Path("/sys/devices/system/cpu/cpufreq").glob("policy*")):
            cores = [int(c) for c in read(policy / "related_cpus", "").split()]
            khz = read(policy / "scaling_cur_freq")
            names = {self._core_names.get(c) for c in cores} - {None}
            name = names.pop() if len(names) == 1 else f"cpu{cores[0]}-{cores[-1]}"
            self.clusters.append(Cluster(name, cores, int(khz) / 1e6 if khz else None))

    def _update_memory(self) -> None:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            info[key] = int(value.split()[0]) * 1024
        self.ram = Usage(info["MemTotal"] - info.get("MemAvailable", info["MemFree"]),
                         info["MemTotal"])
        self.swap = Usage(info.get("SwapTotal", 0) - info.get("SwapFree", 0),
                          info.get("SwapTotal", 0))

    def _update_disk(self) -> None:
        fs = os.statvfs(self.disk_path)
        used = (fs.f_blocks - fs.f_bfree) * fs.f_frsize
        # like df: the space reserved for root does not count as free
        self.disk = Usage(used, used + fs.f_bavail * fs.f_frsize)

    def _update_gpu(self) -> None:
        self.gpu_driver = any(Path("/sys/devices/platform").glob("*/*.gpu/driver"))
        self.gpu_percent = self.gpu_mhz = None
        for dev in Path("/sys/class/devfreq").glob("*"):
            if "gpu" not in dev.name:
                continue
            self.gpu_driver = True
            hz = read(dev / "cur_freq")
            self.gpu_mhz = int(hz) / 1e6 if hz else None
            load = read(dev / "load")  # e.g. "37@600000000Hz", not on every kernel
            if load and load.split("@")[0].isdigit():
                self.gpu_percent = float(load.split("@")[0])
        if self.gpu_percent is None:
            self.gpu_percent = pvr_utilisation()

    def _update_network(self) -> None:
        rx = tx = 0
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, data = line.split(":", 1)
            if name.strip().startswith(SKIP_INTERFACES):
                continue
            fields = data.split()
            rx += int(fields[0])
            tx += int(fields[8])
        now = time.monotonic()
        if self._last_net:
            last, last_rx, last_tx = self._last_net
            self.net_rx = max(0, rx - last_rx) / (now - last)
            self.net_tx = max(0, tx - last_tx) / (now - last)
        self._last_net = (now, rx, tx)
        self.ip = next(iter(ipv4_addresses().values()), None)


def read(path: Path, default: str | None = None) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return default


def core_names() -> dict[int, str]:
    """CPU core number -> core name (e.g. "A76"), from /proc/cpuinfo."""
    names, cpu = {}, None
    for line in (read(Path("/proc/cpuinfo")) or "").splitlines():
        key, _, value = (part.strip() for part in line.partition(":"))
        if key == "processor":
            cpu = int(value)
        elif key == "CPU part" and cpu is not None:
            name = CPU_PARTS.get(int(value, 16))
            if name:
                names[cpu] = name
    return names


def temperatures() -> dict[str, float]:
    """Thermal sensor name -> degrees C, e.g. {"CPU big": 41.6, "GPU": 41.0}."""
    temps = {}
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*"),
                       key=lambda p: int(p.name.removeprefix("thermal_zone"))):
        kind, value = read(zone / "type"), read(zone / "temp")
        if not kind or not value or "idle" in kind:  # *_idle_zone repeat other sensors
            continue
        name = kind.removesuffix("_thermal_zone").removesuffix("_zone")
        label = THERMAL_NAMES.get(name, name.replace("_", " ").upper())
        temps.setdefault(label, int(value) / 1000)
    return temps


def pvr_utilisation() -> float | None:
    """GPU load from the PowerVR driver (pvrsrvkm) debug info. Needs root."""
    match = re.search(r"GPU Utilisation:\s*(\d+)\s*%",
                      read(Path("/sys/kernel/debug/pvr/status")) or "")
    return float(match[1]) if match else None


def fan_percent() -> float | None:
    for hwmon in Path("/sys/class/hwmon").glob("hwmon*"):
        if "fan" in (read(hwmon / "name") or ""):
            pwm = read(hwmon / "pwm1")
            if pwm and pwm.isdigit():
                return 100 * int(pwm) / 255
    return None


def ipv4_addresses() -> dict[str, str]:
    """Network interface -> IPv4 address, for interfaces that have one."""
    addresses = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _, name in socket.if_nameindex():
            if name.startswith(SKIP_INTERFACES):
                continue
            try:
                # SIOCGIFADDR: the address of one interface, nothing is sent
                answer = fcntl.ioctl(sock.fileno(), 0x8915, struct.pack("256s", name.encode()[:15]))
            except OSError:
                continue
            addresses[name] = socket.inet_ntoa(answer[20:24])
    return addresses
