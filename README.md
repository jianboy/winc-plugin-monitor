# System Monitor (jianboy.onitor)

English · [简体中文](README.zh-CN.md)

Real-time system monitoring for CPU, memory, disk, processes, and network I/O in Winc, featuring a zero-dependency interactive terminal dashboard (TUI), a dark-mode Web UI, and a quick clipboard snapshot command.

![](docs/shortcut.png)

## Features

- **Overview**: Total CPU usage, per-core bars, 1/5/15-min load average, memory & available RAM, root disk usage & mount points, live network Rx/Tx rates with sparklines, and uptime.
- **Processes**: Sort by CPU, memory, or PID, filter in Web UI, and terminate selected processes with confirmation.
- **Disks**: Partition usage bars and live read/write I/O throughput.
- **Network**: Per-interface live download/upload speeds and cumulative traffic totals.
- **Quick Snapshot**: Copy a concise one-line system summary to the clipboard.

## Commands & Keybindings

| Command | Shortcut | Description |
| --- | --- | --- |
| `Monitor: Open Real-Time Monitor` | `Ctrl+Alt+M` | Launch the interactive terminal dashboard (also available on the status bar). |
| `Monitor: View Processes` | - | Open directly in the Processes tab. |
| `Monitor: View Disks & I/O` | - | Open directly in the Disks tab. |
| `Monitor: View Network Traffic` | - | Open directly in the Network tab. |
| `Monitor: Start Web Dashboard` | - | Start the local Web dashboard server (default `http://127.0.0.1:18890`). |
| `Monitor: Copy System Snapshot` | - | Copy a single-line resource summary to the clipboard. |

## Requirements

- **Linux / macOS**: `python3` (zero third-party dependencies required; optional `psutil` enhances macOS/Windows metrics).
- **Windows**: Python 3 (`py` launcher).
