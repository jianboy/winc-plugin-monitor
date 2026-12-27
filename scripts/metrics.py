#!/usr/bin/env python3
"""Cross-platform system metrics collector with zero mandatory third-party dependencies."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class CpuMetrics:
    total_percent: float = 0.0
    per_core: List[float] = field(default_factory=list)
    logical_cores: int = 1
    load_1: float = 0.0
    load_5: float = 0.0
    load_15: float = 0.0


@dataclass
class MemoryMetrics:
    total_bytes: int = 0
    used_bytes: int = 0
    available_bytes: int = 0
    percent: float = 0.0
    swap_total_bytes: int = 0
    swap_used_bytes: int = 0


@dataclass
class DiskPartition:
    mountpoint: str
    device: str
    fstype: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float


@dataclass
class DiskIoMetrics:
    read_bytes_per_sec: float = 0.0
    write_bytes_per_sec: float = 0.0
    read_bytes_total: int = 0
    write_bytes_total: int = 0


@dataclass
class NetInterface:
    name: str
    rx_bytes_per_sec: float = 0.0
    tx_bytes_per_sec: float = 0.0
    rx_bytes_total: int = 0
    tx_bytes_total: int = 0


@dataclass
class NetworkMetrics:
    rx_bytes_per_sec: float = 0.0
    tx_bytes_per_sec: float = 0.0
    rx_bytes_total: int = 0
    tx_bytes_total: int = 0
    interfaces: List[NetInterface] = field(default_factory=list)


@dataclass
class ProcessInfo:
    pid: int
    name: str
    cpu_percent: float
    memory_percent: float
    memory_bytes: int
    state: str
    command: str


@dataclass
class SystemSnapshot:
    timestamp: float
    hostname: str
    os_name: str
    arch: str
    uptime_seconds: float
    cpu: CpuMetrics
    memory: MemoryMetrics
    disks: List[DiskPartition]
    disk_io: DiskIoMetrics
    network: NetworkMetrics
    processes: List[ProcessInfo]


def format_bytes(num_bytes: float, per_sec: bool = False) -> str:
    """Format byte count using IEC units (KiB, MiB, GiB, TiB)."""
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    val = max(0.0, float(num_bytes))
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    suffix = "/s" if per_sec else ""
    if idx == 0:
        return f"{int(val)} {units[idx]}{suffix}"
    if val >= 100:
        return f"{val:.0f} {units[idx]}{suffix}"
    return f"{val:.1f} {units[idx]}{suffix}"


def format_uptime(seconds: float) -> str:
    """Format uptime seconds into a concise human-readable duration."""
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def kill_process(pid: int, force: bool = False) -> Tuple[bool, str]:
    """Terminate or kill a process by PID."""
    try:
        sig = signal.SIGKILL if (force and hasattr(signal, "SIGKILL")) else signal.SIGTERM
        os.kill(pid, sig)
        return True, f"Sent signal to PID {pid}"
    except ProcessLookupError:
        return False, f"Process {pid} no longer exists"
    except PermissionError:
        return False, f"Permission denied for PID {pid}"
    except OSError as exc:
        return False, str(exc)


class SystemCollector:
    """Stateful system metrics collector computing delta rates between samples."""

    def __init__(self) -> None:
        self._system = platform.system().lower()
        self._prev_cpu: Optional[Dict[str, Tuple[int, int]]] = None
        self._prev_disk_io: Optional[Tuple[int, int, float]] = None
        self._prev_net: Optional[Tuple[Dict[str, Tuple[int, int]], float]] = None
        self._prev_proc_cpu: Dict[int, int] = {}
        self._prev_total_cpu_ticks: Optional[int] = None
        self._page_size = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096

    def collect(self, process_limit: int = 40, sort_by: str = "cpu") -> SystemSnapshot:
        """Collect a complete system snapshot."""
        now = time.time()
        if self._system == "linux":
            return self._collect_linux(now, process_limit, sort_by)
        return self._collect_fallback(now, process_limit, sort_by)

    def _collect_linux(self, now: float, process_limit: int, sort_by: str) -> SystemSnapshot:
        cpu, total_ticks_delta = self._read_linux_cpu()
        memory = self._read_linux_memory()
        disks = self._read_posix_disks()
        disk_io = self._read_linux_disk_io(now)
        network = self._read_linux_network(now)
        uptime = self._read_linux_uptime()
        processes = self._read_linux_processes(
            memory.total_bytes, total_ticks_delta, cpu.logical_cores, process_limit, sort_by
        )
        return SystemSnapshot(
            timestamp=now,
            hostname=socket.gethostname(),
            os_name=f"{platform.system()} {platform.release()}",
            arch=platform.machine(),
            uptime_seconds=uptime,
            cpu=cpu,
            memory=memory,
            disks=disks,
            disk_io=disk_io,
            network=network,
            processes=processes,
        )

    def _read_linux_cpu(self) -> Tuple[CpuMetrics, int]:
        current: Dict[str, Tuple[int, int]] = {}
        total_ticks_all = 0
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                for line in fh:
                    if not line.startswith("cpu"):
                        continue
                    parts = line.split()
                    name = parts[0]
                    vals = [int(x) for x in parts[1:11]]
                    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                    total = sum(vals)
                    current[name] = (idle, total)
                    if name == "cpu":
                        total_ticks_all = total
        except OSError:
            pass

        total_pct = 0.0
        per_core: List[float] = []
        total_ticks_delta = 0

        if self._prev_cpu and "cpu" in current and "cpu" in self._prev_cpu:
            prev_idle, prev_total = self._prev_cpu["cpu"]
            cur_idle, cur_total = current["cpu"]
            total_delta = max(0, cur_total - prev_total)
            idle_delta = max(0, cur_idle - prev_idle)
            total_ticks_delta = total_delta
            if total_delta > 0:
                total_pct = max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))

            core_idx = 0
            while f"cpu{core_idx}" in current:
                cname = f"cpu{core_idx}"
                ci, ct = current[cname]
                pi, pt = self._prev_cpu.get(cname, (ci, ct))
                dt = max(0, ct - pt)
                di = max(0, ci - pi)
                pct = max(0.0, min(100.0, (1.0 - di / dt) * 100.0)) if dt > 0 else 0.0
                per_core.append(round(pct, 1))
                core_idx += 1
        else:
            core_count = sum(1 for k in current if k != "cpu")
            per_core = [0.0] * max(1, core_count)

        self._prev_cpu = current
        self._prev_total_cpu_ticks = total_ticks_all

        load_1 = load_5 = load_15 = 0.0
        try:
            load_1, load_5, load_15 = os.getloadavg()
        except OSError:
            pass

        logical = len(per_core) if per_core else (os.cpu_count() or 1)
        return (
            CpuMetrics(
                total_percent=round(total_pct, 1),
                per_core=per_core,
                logical_cores=logical,
                load_1=round(load_1, 2),
                load_5=round(load_5, 2),
                load_15=round(load_15, 2),
            ),
            total_ticks_delta,
        )

    def _read_linux_memory(self) -> MemoryMetrics:
        info: Dict[str, int] = {}
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if ":" not in line:
                        continue
                    key, rest = line.split(":", 1)
                    num = rest.strip().split()[0]
                    info[key] = int(num) * 1024
        except OSError:
            return MemoryMetrics()

        total = info.get("MemTotal", 0)
        avail = info.get("MemAvailable", info.get("MemFree", 0))
        used = max(0, total - avail)
        pct = round((used / total) * 100.0, 1) if total > 0 else 0.0
        swap_total = info.get("SwapTotal", 0)
        swap_free = info.get("SwapFree", 0)
        return MemoryMetrics(
            total_bytes=total,
            used_bytes=used,
            available_bytes=avail,
            percent=pct,
            swap_total_bytes=swap_total,
            swap_used_bytes=max(0, swap_total - swap_free),
        )

    def _read_linux_uptime(self) -> float:
        try:
            with open("/proc/uptime", "r", encoding="utf-8") as fh:
                return float(fh.read().split()[0])
        except (OSError, ValueError, IndexError):
            return 0.0

    def _read_posix_disks(self) -> List[DiskPartition]:
        partitions: List[DiskPartition] = []
        seen_devices = set()
        ignore_fs = {
            "proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "cgroup", "cgroup2",
            "pstore", "bpf", "tracefs", "debugfs", "securityfs", "fusectl",
            "configfs", "hugetlbfs", "mqueue", "overlay", "squashfs", "autofs",
            "nsfs", "ramfs", "rpc_pipefs",
        }
        mounts: List[Tuple[str, str, str]] = []
        if os.path.exists("/proc/mounts"):
            try:
                with open("/proc/mounts", "r", encoding="utf-8") as fh:
                    for line in fh:
                        parts = line.split()
                        if len(parts) < 3:
                            continue
                        dev, mnt, fstype = parts[0], parts[1], parts[2]
                        if fstype in ignore_fs:
                            continue
                        if not (dev.startswith("/") or mnt == "/"):
                            continue
                        mounts.append((dev, mnt, fstype))
            except OSError:
                pass
        if not mounts:
            mounts = [("/", "/", "unknown")]

        for dev, mnt, fstype in mounts:
            if mnt != "/" and dev in seen_devices:
                continue
            try:
                usage = shutil.disk_usage(mnt)
            except OSError:
                continue
            if usage.total <= 0:
                continue
            seen_devices.add(dev)
            used = usage.total - usage.free
            pct = round((used / usage.total) * 100.0, 1)
            partitions.append(
                DiskPartition(
                    mountpoint=mnt,
                    device=dev,
                    fstype=fstype,
                    total_bytes=usage.total,
                    used_bytes=used,
                    free_bytes=usage.free,
                    percent=pct,
                )
            )
        partitions.sort(key=lambda p: (0 if p.mountpoint == "/" else 1, p.mountpoint))
        return partitions

    def _read_linux_disk_io(self, now: float) -> DiskIoMetrics:
        read_bytes = 0
        write_bytes = 0
        try:
            with open("/proc/diskstats", "r", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) < 14:
                        continue
                    name = parts[2]
                    if name.startswith(("loop", "ram", "dm-")):
                        continue
                    # Skip partition numbers like sda1 if sda is present; keep nvme0n1, sda, vda, xvda
                    if len(name) > 1 and name[-1].isdigit() and not name.startswith("nvme"):
                        continue
                    if name.startswith("nvme") and "p" in name.split("n", 1)[-1]:
                        continue
                    sectors_read = int(parts[5])
                    sectors_written = int(parts[9])
                    read_bytes += sectors_read * 512
                    write_bytes += sectors_written * 512
        except OSError:
            return DiskIoMetrics()

        read_rate = write_rate = 0.0
        if self._prev_disk_io:
            pr, pw, pt = self._prev_disk_io
            dt = now - pt
            if dt > 0:
                read_rate = max(0.0, (read_bytes - pr) / dt)
                write_rate = max(0.0, (write_bytes - pw) / dt)
        self._prev_disk_io = (read_bytes, write_bytes, now)
        return DiskIoMetrics(
            read_bytes_per_sec=round(read_rate, 1),
            write_bytes_per_sec=round(write_rate, 1),
            read_bytes_total=read_bytes,
            write_bytes_total=write_bytes,
        )

    def _read_linux_network(self, now: float) -> NetworkMetrics:
        current: Dict[str, Tuple[int, int]] = {}
        try:
            with open("/proc/net/dev", "r", encoding="utf-8") as fh:
                for line in fh.readlines()[2:]:
                    if ":" not in line:
                        continue
                    iface, rest = line.split(":", 1)
                    iface = iface.strip()
                    if iface == "lo":
                        continue
                    cols = rest.split()
                    if len(cols) < 10:
                        continue
                    current[iface] = (int(cols[0]), int(cols[8]))
        except OSError:
            return NetworkMetrics()

        total_rx = sum(v[0] for v in current.values())
        total_tx = sum(v[1] for v in current.values())
        rx_rate_all = tx_rate_all = 0.0
        interfaces: List[NetInterface] = []

        prev_map, prev_time = self._prev_net if self._prev_net else ({}, now)
        dt = now - prev_time if self._prev_net else 0.0

        for iface, (rx, tx) in sorted(current.items()):
            rx_r = tx_r = 0.0
            if dt > 0 and iface in prev_map:
                prx, ptx = prev_map[iface]
                rx_r = max(0.0, (rx - prx) / dt)
                tx_r = max(0.0, (tx - ptx) / dt)
            rx_rate_all += rx_r
            tx_rate_all += tx_r
            interfaces.append(
                NetInterface(
                    name=iface,
                    rx_bytes_per_sec=round(rx_r, 1),
                    tx_bytes_per_sec=round(tx_r, 1),
                    rx_bytes_total=rx,
                    tx_bytes_total=tx,
                )
            )

        self._prev_net = (current, now)
        interfaces.sort(key=lambda i: i.rx_bytes_per_sec + i.tx_bytes_per_sec, reverse=True)
        return NetworkMetrics(
            rx_bytes_per_sec=round(rx_rate_all, 1),
            tx_bytes_per_sec=round(tx_rate_all, 1),
            rx_bytes_total=total_rx,
            tx_bytes_total=total_tx,
            interfaces=interfaces,
        )

    def _read_linux_processes(
        self,
        total_mem: int,
        total_ticks_delta: int,
        logical_cores: int,
        limit: int,
        sort_by: str,
    ) -> List[ProcessInfo]:
        procs: List[ProcessInfo] = []
        new_proc_cpu: Dict[int, int] = {}

        try:
            entries = os.listdir("/proc")
        except OSError:
            return procs

        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            stat_path = f"/proc/{pid}/stat"
            try:
                with open(stat_path, "r", encoding="utf-8", errors="replace") as fh:
                    raw = fh.read()
                rparen = raw.rfind(")")
                if rparen == -1:
                    continue
                lparen = raw.find("(")
                name = raw[lparen + 1 : rparen]
                rest = raw[rparen + 2 :].split()
                if len(rest) < 22:
                    continue
                state = rest[0]
                utime = int(rest[11])
                stime = int(rest[12])
                rss_pages = int(rest[21])
            except (OSError, ValueError):
                continue

            proc_ticks = utime + stime
            new_proc_cpu[pid] = proc_ticks
            cpu_pct = 0.0
            if pid in self._prev_proc_cpu and total_ticks_delta > 0:
                delta_p = max(0, proc_ticks - self._prev_proc_cpu[pid])
                cpu_pct = min(100.0 * logical_cores, (delta_p / total_ticks_delta) * 100.0 * logical_cores)

            rss_bytes = rss_pages * self._page_size
            mem_pct = (rss_bytes / total_mem) * 100.0 if total_mem > 0 else 0.0

            cmdline = name
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as fh:
                    cmd_raw = fh.read().replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
                    if cmd_raw:
                        cmdline = cmd_raw
            except OSError:
                pass

            procs.append(
                ProcessInfo(
                    pid=pid,
                    name=name,
                    cpu_percent=round(cpu_pct, 1),
                    memory_percent=round(mem_pct, 1),
                    memory_bytes=rss_bytes,
                    state=state,
                    command=cmdline[:160],
                )
            )

        self._prev_proc_cpu = new_proc_cpu
        if sort_by == "mem":
            procs.sort(key=lambda p: (p.memory_bytes, p.cpu_percent), reverse=True)
        elif sort_by == "pid":
            procs.sort(key=lambda p: p.pid)
        else:
            procs.sort(key=lambda p: (p.cpu_percent, p.memory_bytes), reverse=True)
        return procs[:limit]

    def _collect_fallback(self, now: float, process_limit: int, sort_by: str) -> SystemSnapshot:
        """Fallback collector for macOS / Windows using optional psutil or standard CLI tools."""
        try:
            import psutil  # type: ignore

            per_core = [round(x, 1) for x in psutil.cpu_percent(percpu=True)]
            total_cpu = round(sum(per_core) / max(1, len(per_core)), 1) if per_core else psutil.cpu_percent()
            vm = psutil.virtual_memory()
            sw = psutil.swap_memory()
            try:
                l1, l5, l15 = os.getloadavg()
            except OSError:
                l1 = l5 = l15 = 0.0
            disks = []
            for p in psutil.disk_partitions(all=False):
                try:
                    u = psutil.disk_usage(p.mountpoint)
                    disks.append(
                        DiskPartition(
                            mountpoint=p.mountpoint,
                            device=p.device,
                            fstype=p.fstype,
                            total_bytes=u.total,
                            used_bytes=u.used,
                            free_bytes=u.free,
                            percent=round(u.percent, 1),
                        )
                    )
                except OSError:
                    continue
            dio = psutil.disk_io_counters()
            rx_r = tx_r = dr = dw = 0.0
            if dio:
                if self._prev_disk_io:
                    pr, pw, pt = self._prev_disk_io
                    dt = max(0.001, now - pt)
                    dr = max(0.0, (dio.read_bytes - pr) / dt)
                    dw = max(0.0, (dio.write_bytes - pw) / dt)
                self._prev_disk_io = (dio.read_bytes, dio.write_bytes, now)
            nio = psutil.net_io_counters(pernic=True)
            ifaces = []
            prev_map, prev_time = self._prev_net if self._prev_net else ({}, now)
            dt = now - prev_time if self._prev_net else 0.0
            cur_map = {}
            tot_rx = tot_tx = 0
            for name, c in nio.items():
                if name.startswith("lo"):
                    continue
                cur_map[name] = (c.bytes_recv, c.bytes_sent)
                tot_rx += c.bytes_recv
                tot_tx += c.bytes_sent
                ir = it = 0.0
                if dt > 0 and name in prev_map:
                    ir = max(0.0, (c.bytes_recv - prev_map[name][0]) / dt)
                    it = max(0.0, (c.bytes_sent - prev_map[name][1]) / dt)
                rx_r += ir
                tx_r += it
                ifaces.append(NetInterface(name, round(ir, 1), round(it, 1), c.bytes_recv, c.bytes_sent))
            self._prev_net = (cur_map, now)

            procs = []
            for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent", "memory_info", "status", "cmdline"]):
                info = proc.info
                rss = info["memory_info"].rss if info.get("memory_info") else 0
                cmd = " ".join(info.get("cmdline") or []) or (info.get("name") or "")
                procs.append(
                    ProcessInfo(
                        pid=info["pid"],
                        name=info.get("name") or str(info["pid"]),
                        cpu_percent=round(info.get("cpu_percent") or 0.0, 1),
                        memory_percent=round(info.get("memory_percent") or 0.0, 1),
                        memory_bytes=rss,
                        state=(info.get("status") or "?")[:1].upper(),
                        command=cmd[:160],
                    )
                )
            if sort_by == "mem":
                procs.sort(key=lambda p: p.memory_bytes, reverse=True)
            elif sort_by == "pid":
                procs.sort(key=lambda p: p.pid)
            else:
                procs.sort(key=lambda p: p.cpu_percent, reverse=True)

            return SystemSnapshot(
                timestamp=now,
                hostname=socket.gethostname(),
                os_name=f"{platform.system()} {platform.release()}",
                arch=platform.machine(),
                uptime_seconds=max(0.0, now - psutil.boot_time()),
                cpu=CpuMetrics(
                    total_percent=round(total_cpu, 1),
                    per_core=per_core,
                    logical_cores=psutil.cpu_count() or 1,
                    load_1=round(l1, 2),
                    load_5=round(l5, 2),
                    load_15=round(l15, 2),
                ),
                memory=MemoryMetrics(
                    total_bytes=vm.total,
                    used_bytes=vm.used,
                    available_bytes=vm.available,
                    percent=round(vm.percent, 1),
                    swap_total_bytes=sw.total,
                    swap_used_bytes=sw.used,
                ),
                disks=disks,
                disk_io=DiskIoMetrics(round(dr, 1), round(dw, 1), dio.read_bytes if dio else 0, dio.write_bytes if dio else 0),
                network=NetworkMetrics(round(rx_r, 1), round(tx_r, 1), tot_rx, tot_tx, ifaces),
                processes=procs[:process_limit],
            )
        except ImportError:
            # Minimal standard-library fallback when psutil is not installed on non-Linux OS
            disks = self._read_posix_disks()
            procs = self._read_ps_processes(process_limit, sort_by)
            return SystemSnapshot(
                timestamp=now,
                hostname=socket.gethostname(),
                os_name=f"{platform.system()} {platform.release()}",
                arch=platform.machine(),
                uptime_seconds=0.0,
                cpu=CpuMetrics(logical_cores=os.cpu_count() or 1),
                memory=MemoryMetrics(),
                disks=disks,
                disk_io=DiskIoMetrics(),
                network=NetworkMetrics(),
                processes=procs,
            )

    def _read_ps_processes(self, limit: int, sort_by: str) -> List[ProcessInfo]:
        procs: List[ProcessInfo] = []
        try:
            out = subprocess.check_output(["ps", "-axo", "pid,pcpu,pmem,rss,comm"], text=True, timeout=2)
            for line in out.splitlines()[1:]:
                parts = line.split(None, 4)
                if len(parts) < 5:
                    continue
                procs.append(
                    ProcessInfo(
                        pid=int(parts[0]),
                        name=os.path.basename(parts[4]),
                        cpu_percent=float(parts[1]),
                        memory_percent=float(parts[2]),
                        memory_bytes=int(parts[3]) * 1024,
                        state="R",
                        command=parts[4][:160],
                    )
                )
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        if sort_by == "mem":
            procs.sort(key=lambda p: p.memory_bytes, reverse=True)
        elif sort_by == "pid":
            procs.sort(key=lambda p: p.pid)
        else:
            procs.sort(key=lambda p: p.cpu_percent, reverse=True)
        return procs[:limit]


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect system metrics.")
    parser.add_argument("--json", action="store_true", help="Print a JSON snapshot after a short sample.")
    parser.add_argument("--summary", action="store_true", help="Print a one-line summary for clipboard.")
    parser.add_argument("--limit", type=int, default=20, help="Process limit.")
    args = parser.parse_args()

    collector = SystemCollector()
    collector.collect(process_limit=args.limit)
    time.sleep(0.35)
    snap = collector.collect(process_limit=args.limit)

    if args.summary:
        root_disk = snap.disks[0] if snap.disks else None
        disk_str = f"{root_disk.percent:.0f}% ({format_bytes(root_disk.used_bytes)}/{format_bytes(root_disk.total_bytes)})" if root_disk else "N/A"
        print(
            f"[{snap.hostname}] CPU {snap.cpu.total_percent:.1f}% (Load {snap.cpu.load_1:.2f}) | "
            f"RAM {snap.memory.percent:.1f}% ({format_bytes(snap.memory.used_bytes)}/{format_bytes(snap.memory.total_bytes)}) | "
            f"Disk {disk_str} | "
            f"Net ↓{format_bytes(snap.network.rx_bytes_per_sec, True)} ↑{format_bytes(snap.network.tx_bytes_per_sec, True)}"
        )
    else:
        print(json.dumps(asdict(snap), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
