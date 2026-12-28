# System Monitor For Winc

English · [简体中文](README.zh-CN.md)

Real-time system monitoring for CPU, memory, disk, processes, and network I/O on Linux (including SSH remote servers) in Winc, featuring a zero-dependency interactive terminal dashboard (TUI).

Light theme:

![](docs/shortcut.png)

Dark theme:

![](docs/short-night.png)

## Features

- **Overview**: Total CPU usage, per-core bars, 1/5/15-min load average, memory & available RAM, root disk usage & mount points, live network Rx/Tx rates with sparklines, and uptime.
- **Processes**: Sort by CPU, memory, or PID, and terminate selected processes with confirmation.
- **Disks**: Partition usage bars and live read/write I/O throughput.
- **Network**: Per-interface live download/upload speeds and cumulative traffic totals.

## Commands & Keybindings

| Command | Shortcut | Description |
| --- | --- | --- |
| `Monitor: Open Real-Time Monitor` | `Ctrl+Alt+M` | Launch the interactive terminal dashboard (also available on the status bar). |
| `Monitor: View Processes` | - | Open directly in the Processes tab. |
| `Monitor: View Disks & I/O` | - | Open directly in the Disks tab. |
| `Monitor: View Network Traffic` | - | Open directly in the Network tab. |

### Terminal Panel Shortcuts

- `1` / `2` / `3` / `4` or `Tab`: Switch between Overview / Processes / Disks / Network tabs
- `i`: Cycle refresh interval (`1s` / `2s` / `5s`)
- `Space`: Pause / resume sampling
- `c` / `m` / `p`: Sort processes by CPU / Memory / PID
- `↑` / `↓` or `j` / `k`: Move process selection; `x` to terminate selected process (press `y` to confirm)
- `q`: Quit monitor

## Requirements

- **Linux** (local or SSH remote hosts): `python3` (zero third-party dependencies required).
