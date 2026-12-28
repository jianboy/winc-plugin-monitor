#!/usr/bin/env python3
"""Zero-dependency terminal UI for real-time system monitoring in Winc."""

from __future__ import annotations

import argparse
import os
import re
import select
import shutil
import sys
import time
from collections import deque
from typing import Deque, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from metrics import SystemCollector, SystemSnapshot, format_bytes, format_uptime, kill_process

# ANSI escape helpers
ESC = "\033"
RESET = f"{ESC}[0m"
BOLD = f"{ESC}[1m"
DIM = f"{ESC}[2m"
CYAN = f"{ESC}[38;5;45m"
GREEN = f"{ESC}[38;5;48m"
YELLOW = f"{ESC}[38;5;214m"
PURPLE = f"{ESC}[38;5;141m"
RED = f"{ESC}[38;5;203m"
GRAY = f"{ESC}[38;5;244m"
WHITE = f"{ESC}[38;5;255m"
BG_ACTIVE = f"{ESC}[48;5;238m"
BG_SEL = f"{ESC}[48;5;24m"

SPARK_CHARS = "▁▂▃▄▅▆▇█"
ANSI_RE = re.compile(r"\033\[[0-9;]*m")

TABS = [
    ("overview", "1 概览"),
    ("processes", "2 进程"),
    ("disks", "3 磁盘"),
    ("network", "4 网络"),
]


def visible_len(text: str) -> int:
    """Return printable width of text (ignoring ANSI codes, counting CJK as 2)."""
    clean = ANSI_RE.sub("", text)
    width = 0
    for ch in clean:
        code = ord(ch)
        if 0x4E00 <= code <= 0x9FFF or 0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFFEF:
            width += 2
        else:
            width += 1
    return width


def pad_right(text: str, target_width: int) -> str:
    """Pad text with spaces on the right to reach target printable width."""
    diff = target_width - visible_len(text)
    return text + (" " * max(0, diff))


def make_bar(percent: float, width: int = 18, color: str = CYAN) -> str:
    """Render a compact horizontal progress bar."""
    pct = max(0.0, min(100.0, percent))
    filled = int(round((pct / 100.0) * width))
    return f"{color}{'━' * filled}{GRAY}{'─' * max(0, width - filled)}{RESET}"


def make_sparkline(values: Deque[float], width: int = 24, max_val: float = 100.0, color: str = CYAN) -> str:
    """Render a sparkline from recent numeric samples."""
    if width <= 0:
        return ""
    data = list(values)[-width:]
    if len(data) < width:
        data = [0.0] * (width - len(data)) + data
    peak = max(max_val, max(data) if data else 1.0, 1e-6)
    chars = []
    for v in data:
        idx = int(min(len(SPARK_CHARS) - 1, max(0, (v / peak) * (len(SPARK_CHARS) - 1))))
        chars.append(SPARK_CHARS[idx])
    return f"{color}{''.join(chars)}{RESET}"


class KeyReader:
    """Non-blocking single-key reader for POSIX and Windows terminals."""

    def __init__(self) -> None:
        self._is_windows = os.name == "nt"
        self._fd: Optional[int] = None
        self._old_attrs = None

    def __enter__(self) -> "KeyReader":
        if not self._is_windows and sys.stdin.isatty():
            import termios
            import tty

            self._fd = sys.stdin.fileno()
            self._old_attrs = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
        return self

    def __exit__(self, *args: object) -> None:
        if not self._is_windows and self._fd is not None and self._old_attrs is not None:
            import termios

            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_attrs)

    def read_key(self, timeout: float) -> Optional[str]:
        if self._is_windows:
            import msvcrt

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    return ch
                time.sleep(0.05)
            return None

        if self._fd is None:
            time.sleep(timeout)
            return None

        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if not ready:
            return None
        ch = os.read(self._fd, 1).decode("utf-8", errors="ignore")
        if ch == "\033":
            r2, _, _ = select.select([sys.stdin], [], [], 0.02)
            if r2:
                seq = os.read(self._fd, 2).decode("utf-8", errors="ignore")
                if seq == "[A":
                    return "UP"
                if seq == "[B":
                    return "DOWN"
            return "ESC"
        return ch


class MonitorTui:
    """Interactive terminal monitor dashboard."""

    def __init__(self, interval: int, default_tab: str, process_limit: int) -> None:
        self.interval = interval if interval in (1, 2, 5) else 2
        self.tab = default_tab if default_tab in {t[0] for t in TABS} else "overview"
        self.process_limit = process_limit
        self.paused = False
        self.sort_by = "cpu"
        self.selected_idx = 0
        self.confirm_kill_pid: Optional[int] = None
        self.status_msg = ""
        self.collector = SystemCollector()

        self.cpu_hist: Deque[float] = deque(maxlen=40)
        self.mem_hist: Deque[float] = deque(maxlen=40)
        self.rx_hist: Deque[float] = deque(maxlen=40)
        self.tx_hist: Deque[float] = deque(maxlen=40)
        self.last_snap: Optional[SystemSnapshot] = None

    def sample(self) -> SystemSnapshot:
        snap = self.collector.collect(process_limit=self.process_limit, sort_by=self.sort_by)
        self.cpu_hist.append(snap.cpu.total_percent)
        self.mem_hist.append(snap.memory.percent)
        self.rx_hist.append(snap.network.rx_bytes_per_sec)
        self.tx_hist.append(snap.network.tx_bytes_per_sec)
        self.last_snap = snap
        if snap.processes:
            self.selected_idx = max(0, min(self.selected_idx, len(snap.processes) - 1))
        return snap

    def render(self, snap: SystemSnapshot) -> str:
        cols, rows = shutil.get_terminal_size((96, 30))
        width = max(56, cols - 1)
        lines: List[str] = []

        # Header
        state_badge = f"{YELLOW}[已暂停]{RESET}" if self.paused else f"{GREEN}[实时]{RESET}"
        header = (
            f"{BOLD}{CYAN}● 系统监控{RESET}  {state_badge}  "
            f"{GRAY}刷新:{RESET} {WHITE}{self.interval}s{RESET} {GRAY}(i){RESET}  "
            f"{GRAY}暂停:{RESET} {WHITE}Space{RESET}  "
            f"{GRAY}退出:{RESET} {WHITE}q{RESET}"
        )
        lines.append(header)

        # Tabs
        tab_parts = []
        for tid, label in TABS:
            if tid == self.tab:
                tab_parts.append(f"{BG_ACTIVE}{BOLD}{WHITE} {label} {RESET}")
            else:
                tab_parts.append(f"{GRAY} {label} {RESET}")
        lines.append("  ".join(tab_parts))
        lines.append(f"{GRAY}{'─' * min(width, 100)}{RESET}")

        if self.tab == "overview":
            lines.extend(self._render_overview(snap, width))
        elif self.tab == "processes":
            lines.extend(self._render_processes(snap, width, rows - 7))
        elif self.tab == "disks":
            lines.extend(self._render_disks(snap, width))
        elif self.tab == "network":
            lines.extend(self._render_network(snap, width))

        if self.status_msg:
            lines.append("")
            lines.append(f"{YELLOW}{self.status_msg}{RESET}")

        return "\n".join(lines[: max(10, rows - 1)])

    def _render_overview(self, snap: SystemSnapshot, width: int) -> List[str]:
        out: List[str] = []
        half = max(28, min(48, width // 2 - 2))
        spark_w = max(12, half - 6)

        root_disk = snap.disks[0] if snap.disks else None
        disk_pct = f"{root_disk.percent:.0f}%" if root_disk else "N/A"
        disk_sub = (
            f"{format_bytes(root_disk.used_bytes)} / {format_bytes(root_disk.total_bytes)}"
            if root_disk
            else "无挂载信息"
        )

        # Row 1: CPU & Memory
        c_title = f"{CYAN}{BOLD}CPU{RESET}  {BOLD}{CYAN}{snap.cpu.total_percent:5.1f}%{RESET}"
        m_title = f"{GREEN}{BOLD}内存{RESET} {BOLD}{GREEN}{snap.memory.percent:5.1f}%{RESET}"
        out.append(f"{pad_right(c_title, half)}  {m_title}")

        c_sub = f"{GRAY}{snap.cpu.logical_cores} 逻辑核 · 负载 {snap.cpu.load_1:.2f}{RESET}"
        m_sub = f"{GRAY}{format_bytes(snap.memory.used_bytes)} / {format_bytes(snap.memory.total_bytes)}{RESET}"
        out.append(f"{pad_right(c_sub, half)}  {m_sub}")

        c_spk = make_sparkline(self.cpu_hist, spark_w, 100.0, CYAN)
        m_spk = make_sparkline(self.mem_hist, spark_w, 100.0, GREEN)
        out.append(f"{pad_right(c_spk, half)}  {m_spk}")
        out.append("")

        # Row 2: Main Disk & Network
        d_title = f"{YELLOW}{BOLD}主磁盘{RESET} {BOLD}{YELLOW}{disk_pct}{RESET}"
        n_title = (
            f"{PURPLE}{BOLD}网络{RESET} "
            f"{PURPLE}↓ {format_bytes(snap.network.rx_bytes_per_sec, True)}{RESET}  "
            f"{CYAN}↑ {format_bytes(snap.network.tx_bytes_per_sec, True)}{RESET}"
        )
        out.append(f"{pad_right(d_title, half)}  {n_title}")

        d_bar = make_bar(root_disk.percent if root_disk else 0.0, min(20, spark_w), YELLOW)
        n_peak = max(1024.0, max(self.rx_hist, default=0.0), max(self.tx_hist, default=0.0))
        n_spk = make_sparkline(self.rx_hist, spark_w, n_peak, PURPLE)
        out.append(f"{pad_right(d_sub, half)}  {n_spk}")
        out.append(pad_right(d_bar, half))
        out.append("")

        # System meta block
        out.append(
            f"{GRAY}主机:{RESET} {WHITE}{snap.hostname}{RESET}  "
            f"{GRAY}系统:{RESET} {WHITE}{snap.os_name} ({snap.arch}){RESET}"
        )
        out.append(
            f"{GRAY}可用内存:{RESET} {WHITE}{format_bytes(snap.memory.available_bytes)}{RESET}  "
            f"{GRAY}负载(1/5/15m):{RESET} {WHITE}{snap.cpu.load_1:.2f} / {snap.cpu.load_5:.2f} / {snap.cpu.load_15:.2f}{RESET}  "
            f"{GRAY}运行时长:{RESET} {WHITE}{format_uptime(snap.uptime_seconds)}{RESET}"
        )
        out.append("")

        # Per-core bars (2 columns)
        out.append(f"{BOLD}{CYAN}CPU 核心分布 ({snap.cpu.logical_cores} 核){RESET}")
        cores = snap.cpu.per_core
        bar_w = max(10, min(20, half - 18))
        for i in range(0, len(cores), 2):
            left = f"{GRAY}Core {i + 1:<2}{RESET} {cores[i]:5.1f}% {make_bar(cores[i], bar_w, CYAN)}"
            if i + 1 < len(cores):
                right = f"{GRAY}Core {i + 2:<2}{RESET} {cores[i + 1]:5.1f}% {make_bar(cores[i + 1], bar_w, CYAN)}"
                out.append(f"{pad_right(left, half)}  {right}")
            else:
                out.append(left)

        out.append("")
        out.append(f"{BOLD}{YELLOW}磁盘挂载分区{RESET}")
        for d in snap.disks[:5]:
            out.append(
                f"{pad_right(d.mountpoint, 18)} "
                f"{make_bar(d.percent, 16, YELLOW)} "
                f"{d.percent:5.1f}%  {GRAY}{format_bytes(d.used_bytes)} / {format_bytes(d.total_bytes)}{RESET}"
            )
        return out

    def _render_processes(self, snap: SystemSnapshot, width: int, max_rows: int) -> List[str]:
        out: List[str] = []
        sort_hint = (
            f"{GRAY}排序:{RESET} "
            f"{CYAN if self.sort_by == 'cpu' else GRAY}[c]CPU{RESET}  "
            f"{CYAN if self.sort_by == 'mem' else GRAY}[m]内存{RESET}  "
            f"{CYAN if self.sort_by == 'pid' else GRAY}[p]PID{RESET}  "
            f"{GRAY}移动: ↑/↓(j/k)  结束进程: x{RESET}"
        )
        out.append(sort_hint)
        out.append(
            f"{BOLD}{'PID':>7}  {'名称':<18} {'CPU%':>6} {'MEM%':>6} {'内存':>9}  {'S':<1}  命令{RESET}"
        )
        cmd_w = max(12, width - 56)
        limit = max(5, max_rows - 2)
        for idx, proc in enumerate(snap.processes[:limit]):
            row = (
                f"{proc.pid:>7}  {proc.name[:18]:<18} "
                f"{proc.cpu_percent:6.1f} {proc.memory_percent:6.1f} "
                f"{format_bytes(proc.memory_bytes):>9}  {proc.state:<1}  {proc.command[:cmd_w]}"
            )
            if idx == self.selected_idx:
                out.append(f"{BG_SEL}{WHITE}{row}{RESET}")
            else:
                out.append(row)
        return out

    def _render_disks(self, snap: SystemSnapshot, width: int) -> List[str]:
        out: List[str] = []
        out.append(
            f"{BOLD}{YELLOW}磁盘实时 I/O{RESET}  "
            f"{GREEN}读取: {format_bytes(snap.disk_io.read_bytes_per_sec, True)}{RESET}  "
            f"{CYAN}写入: {format_bytes(snap.disk_io.write_bytes_per_sec, True)}{RESET}  "
            f"{GRAY}(累计 读 {format_bytes(snap.disk_io.read_bytes_total)} / 写 {format_bytes(snap.disk_io.write_bytes_total)}){RESET}"
        )
        out.append("")
        out.append(f"{BOLD}{'挂载点':<18} {'文件系统':<10} {'使用率':<24} {'已用':>10} {'可用':>10} {'总量':>10}{RESET}")
        for d in snap.disks:
            bar = make_bar(d.percent, 15, YELLOW if d.percent < 85 else RED)
            out.append(
                f"{d.mountpoint[:18]:<18} {d.fstype[:10]:<10} {bar} {d.percent:5.1f}%  "
                f"{format_bytes(d.used_bytes):>10} {format_bytes(d.free_bytes):>10} {format_bytes(d.total_bytes):>10}"
            )
        return out

    def _render_network(self, snap: SystemSnapshot, width: int) -> List[str]:
        out: List[str] = []
        spark_w = max(20, min(50, width - 20))
        peak = max(1024.0, max(self.rx_hist, default=0.0), max(self.tx_hist, default=0.0))
        out.append(
            f"{BOLD}{PURPLE}总下载:{RESET} {PURPLE}{format_bytes(snap.network.rx_bytes_per_sec, True)}{RESET}  "
            f"{make_sparkline(self.rx_hist, spark_w, peak, PURPLE)}"
        )
        out.append(
            f"{BOLD}{CYAN}总上传:{RESET} {CYAN}{format_bytes(snap.network.tx_bytes_per_sec, True)}{RESET}  "
            f"{make_sparkline(self.tx_hist, spark_w, peak, CYAN)}"
        )
        out.append("")
        out.append(f"{BOLD}{'接口':<16} {'下载速率':>14} {'上传速率':>14} {'累计接收':>14} {'累计发送':>14}{RESET}")
        for nic in snap.network.interfaces:
            out.append(
                f"{nic.name[:16]:<16} "
                f"{PURPLE}{format_bytes(nic.rx_bytes_per_sec, True):>14}{RESET} "
                f"{CYAN}{format_bytes(nic.tx_bytes_per_sec, True):>14}{RESET} "
                f"{format_bytes(nic.rx_bytes_total):>14} "
                f"{format_bytes(nic.tx_bytes_total):>14}"
            )
        if not snap.network.interfaces:
            out.append(f"{GRAY}未检测到活跃网络接口。{RESET}")
        return out

    def handle_key(self, key: str) -> bool:
        """Process a keypress; return False to quit."""
        if self.confirm_kill_pid is not None:
            if key.lower() == "y":
                ok, msg = kill_process(self.confirm_kill_pid)
                self.status_msg = msg if ok else f"终止失败: {msg}"
            else:
                self.status_msg = "已取消终止进程"
            self.confirm_kill_pid = None
            return True

        self.status_msg = ""
        if key in ("q", "Q", "\x03"):
            return False
        if key == "1":
            self.tab = "overview"
        elif key == "2":
            self.tab = "processes"
        elif key == "3":
            self.tab = "disks"
        elif key == "4":
            self.tab = "network"
        elif key == "\t":
            ids = [t[0] for t in TABS]
            self.tab = ids[(ids.index(self.tab) + 1) % len(ids)]
        elif key == " ":
            self.paused = not self.paused
        elif key.lower() == "i":
            cycle = {1: 2, 2: 5, 5: 1}
            self.interval = cycle.get(self.interval, 2)
        elif self.tab == "processes":
            if key.lower() == "c":
                self.sort_by = "cpu"
            elif key.lower() == "m":
                self.sort_by = "mem"
            elif key.lower() == "p":
                self.sort_by = "pid"
            elif key in ("UP", "k"):
                self.selected_idx = max(0, self.selected_idx - 1)
            elif key in ("DOWN", "j"):
                if self.last_snap and self.last_snap.processes:
                    self.selected_idx = min(len(self.last_snap.processes) - 1, self.selected_idx + 1)
            elif key.lower() == "x" and self.last_snap and self.last_snap.processes:
                proc = self.last_snap.processes[self.selected_idx]
                self.confirm_kill_pid = proc.pid
                self.status_msg = f"确认向进程 {proc.name} (PID {proc.pid}) 发送 SIGTERM？按 [y] 确认，其他键取消"
        return True

    def run(self) -> None:
        # Prime delta counters
        self.collector.collect(process_limit=self.process_limit, sort_by=self.sort_by)
        time.sleep(0.25)
        snap = self.sample()

        sys.stdout.write(f"{ESC}[?1049h{ESC}[?25l")
        sys.stdout.flush()
        try:
            with KeyReader() as reader:
                next_tick = time.monotonic()
                running = True
                while running:
                    frame = self.render(snap)
                    sys.stdout.write(f"{ESC}[H{ESC}[2J{frame}")
                    sys.stdout.flush()

                    now = time.monotonic()
                    if not self.paused and now >= next_tick:
                        snap = self.sample()
                        next_tick = now + self.interval
                        continue

                    wait = 0.25 if self.paused else max(0.05, min(0.5, next_tick - now))
                    key = reader.read_key(wait)
                    if key is not None:
                        running = self.handle_key(key)
                        if running and not self.paused and key in ("c", "m", "p"):
                            snap = self.sample()
        except KeyboardInterrupt:
            pass
        finally:
            sys.stdout.write(f"{ESC}[?25h{ESC}[?1049l")
            sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Winc System Monitor TUI")
    parser.add_argument("--interval", type=int, default=2)
    parser.add_argument("--tab", default="overview")
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()

    MonitorTui(interval=args.interval, default_tab=args.tab, process_limit=args.limit).run()


if __name__ == "__main__":
    main()
