#!/usr/bin/env python3
"""Lightweight local Web dashboard for Winc System Monitor (zero third-party dependencies)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from metrics import SystemCollector, kill_process

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>系统监控 · Winc Monitor</title>
<style>
  :root {
    --bg: #0d1117;
    --card: #141922;
    --border: #252c38;
    --text: #e6edf3;
    --muted: #8b949e;
    --cyan: #38bdf8;
    --green: #34d399;
    --amber: #f59e0b;
    --purple: #a78bfa;
    --red: #f87171;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
    padding: 16px;
    max-width: 960px;
    margin: 0 auto;
    font-size: 13px;
  }
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
    gap: 10px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 600;
    font-size: 15px;
  }
  .controls {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  select, button {
    background: var(--card);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    cursor: pointer;
  }
  button:hover, select:hover { border-color: #3b4658; }
  .tabs {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    background: #10141c;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 3px;
    margin-bottom: 12px;
    gap: 4px;
  }
  .tab {
    text-align: center;
    padding: 6px 0;
    border-radius: 6px;
    color: var(--muted);
    cursor: pointer;
    border: 1px solid transparent;
    background: transparent;
  }
  .tab.active {
    background: #1b222e;
    color: var(--text);
    border-color: #2f394a;
    font-weight: 500;
  }
  .grid-2 {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 10px;
    margin-bottom: 10px;
  }
  @media (max-width: 600px) { .grid-2 { grid-template-columns: 1fr; } }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
    margin-bottom: 10px;
  }
  .grid-2 .card { margin-bottom: 0; }
  .card-title {
    color: var(--muted);
    font-size: 12px;
    margin-bottom: 6px;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .metric-val {
    font-size: 24px;
    font-weight: 700;
    line-height: 1.2;
    margin-bottom: 4px;
  }
  .metric-sub { color: var(--muted); font-size: 12px; margin-bottom: 8px; }
  .cyan { color: var(--cyan); }
  .green { color: var(--green); }
  .amber { color: var(--amber); }
  .purple { color: var(--purple); }
  svg.spark { width: 100%; height: 38px; display: block; }
  .kv-row {
    display: flex;
    justify-content: space-between;
    padding: 5px 0;
    border-bottom: 1px solid #1d232e;
  }
  .kv-row:last-child { border-bottom: none; }
  .kv-k { color: var(--muted); }
  .cores-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 8px 16px;
    margin-top: 8px;
  }
  .core-item .core-head {
    display: flex;
    justify-content: space-between;
    font-size: 12px;
    margin-bottom: 3px;
  }
  .bar-bg {
    height: 4px;
    background: #1f2633;
    border-radius: 2px;
    overflow: hidden;
  }
  .bar-fill { height: 100%; border-radius: 2px; transition: width 0.25s ease; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid #1d232e; }
  th { color: var(--muted); font-weight: 500; cursor: pointer; }
  tr:hover td { background: #19202b; }
  .btn-kill {
    color: var(--red);
    border-color: #3f2228;
    padding: 2px 8px;
    font-size: 11px;
  }
  .hidden { display: none; }
</style>
</head>
<body>
  <div class="topbar">
    <div class="brand">
      <span class="cyan">◉</span>
      <span>监控</span>
      <span id="hostBadge" style="color:var(--muted);font-weight:400;font-size:12px;"></span>
    </div>
    <div class="controls">
      <select id="intervalSel">
        <option value="1">1 秒</option>
        <option value="2" selected>2 秒</option>
        <option value="5">5 秒</option>
      </select>
      <button id="pauseBtn">⏸ 暂停</button>
    </div>
  </div>

  <div class="tabs">
    <button class="tab active" data-tab="overview">概览</button>
    <button class="tab" data-tab="processes">进程</button>
    <button class="tab" data-tab="disks">磁盘</button>
    <button class="tab" data-tab="network">网络</button>
  </div>

  <div id="view-overview">
    <div class="grid-2">
      <div class="card">
        <div class="card-title"><span class="cyan">▣</span> CPU</div>
        <div class="metric-val cyan" id="cpuVal">0.0%</div>
        <div class="metric-sub" id="cpuSub">--</div>
        <svg class="spark" id="cpuSpark" viewBox="0 0 200 38" preserveAspectRatio="none"></svg>
      </div>
      <div class="card">
        <div class="card-title"><span class="green">▣</span> 内存</div>
        <div class="metric-val green" id="memVal">0.0%</div>
        <div class="metric-sub" id="memSub">--</div>
        <svg class="spark" id="memSpark" viewBox="0 0 200 38" preserveAspectRatio="none"></svg>
      </div>
      <div class="card">
        <div class="card-title"><span class="amber">▣</span> 主磁盘</div>
        <div class="metric-val amber" id="diskVal">0%</div>
        <div class="metric-sub" id="diskSub">--</div>
        <div class="bar-bg" style="margin-top:20px;"><div class="bar-fill" id="diskBar" style="width:0%;background:var(--amber);"></div></div>
      </div>
      <div class="card">
        <div class="card-title"><span class="purple">◈</span> 网络</div>
        <div style="font-size:15px;font-weight:600;margin-bottom:2px;" class="purple" id="netRx">↓ 0 B/s</div>
        <div style="font-size:14px;font-weight:600;margin-bottom:6px;" class="cyan" id="netTx">↑ 0 B/s</div>
        <svg class="spark" id="netSpark" viewBox="0 0 200 38" preserveAspectRatio="none"></svg>
      </div>
    </div>

    <div class="card">
      <div class="kv-row"><span class="kv-k">可用内存</span><span id="availMem">--</span></div>
      <div class="kv-row"><span class="kv-k">负载 · 1 / 5 / 15 分钟</span><span id="loadAvg">--</span></div>
      <div class="kv-row"><span class="kv-k">运行时长</span><span id="uptime">--</span></div>
    </div>

    <div class="card">
      <div class="card-title"><span class="cyan">▣</span> <span id="coresTitle">CPU 核心分布</span></div>
      <div class="cores-grid" id="coresGrid"></div>
    </div>

    <div class="card">
      <div class="card-title"><span class="amber">▣</span> 磁盘挂载分区</div>
      <div id="mountList"></div>
    </div>
  </div>

  <div id="view-processes" class="card hidden">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <span class="card-title" style="margin:0;">运行中进程（点击表头排序）</span>
      <input id="procFilter" placeholder="过滤进程名..." style="background:#0d1117;color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 8px;font-size:12px;" />
    </div>
    <table>
      <thead>
        <tr>
          <th data-sort="pid">PID</th>
          <th>名称</th>
          <th data-sort="cpu">CPU%</th>
          <th data-sort="mem">内存%</th>
          <th>内存</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody id="procBody"></tbody>
    </table>
  </div>

  <div id="view-disks" class="card hidden">
    <div class="card-title"><span class="amber">▣</span> 磁盘 I/O 与分区详情</div>
    <div class="kv-row"><span class="kv-k">实时读取 / 写入</span><span id="diskIoRate">--</span></div>
    <div id="diskDetailList" style="margin-top:10px;"></div>
  </div>

  <div id="view-network" class="card hidden">
    <div class="card-title"><span class="purple">◈</span> 网络接口明细</div>
    <table>
      <thead>
        <tr><th>接口</th><th>下载速率</th><th>上传速率</th><th>累计接收</th><th>累计发送</th></tr>
      </thead>
      <tbody id="netBody"></tbody>
    </table>
  </div>

<script>
const hist = { cpu: [], mem: [], rx: [], tx: [] };
let paused = false;
let sortBy = 'cpu';
let timer = null;
let intervalSec = 2;

function fmtBytes(b, perSec = false) {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  let v = Math.max(0, b || 0), i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  const s = i === 0 ? Math.round(v) : (v >= 100 ? v.toFixed(0) : v.toFixed(1));
  return `${s} ${units[i]}${perSec ? '/s' : ''}`;
}
function fmtUptime(sec) {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return `${d}天${h}小时${m}分`;
}
function renderSpark(svgId, seriesList, maxVal) {
  const el = document.getElementById(svgId);
  const w = 200, h = 38;
  const peak = Math.max(maxVal, ...seriesList.flatMap(s => s.data), 1);
  el.innerHTML = seriesList.map(s => {
    const arr = s.data.slice(-30);
    if (arr.length < 2) return '';
    const pts = arr.map((v, idx) => {
      const x = (idx / (arr.length - 1)) * w;
      const y = h - 2 - (Math.max(0, v) / peak) * (h - 6);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
    return `<polyline fill="none" stroke="${s.color}" stroke-width="1.8" points="${pts}" />`;
  }).join('');
}

async function fetchMetrics() {
  if (paused) return;
  const res = await fetch(`/api/metrics?sort=${sortBy}`);
  const d = await res.json();

  hist.cpu.push(d.cpu.total_percent);
  hist.mem.push(d.memory.percent);
  hist.rx.push(d.network.rx_bytes_per_sec);
  hist.tx.push(d.network.tx_bytes_per_sec);
  for (const k of Object.keys(hist)) if (hist[k].length > 35) hist[k].shift();

  document.getElementById('hostBadge').textContent = `${d.hostname} · ${d.os_name}`;
  document.getElementById('cpuVal').textContent = `${d.cpu.total_percent.toFixed(1)}%`;
  document.getElementById('cpuSub').textContent = `${d.cpu.logical_cores} 逻辑核 · 负载 ${d.cpu.load_1.toFixed(2)}`;
  renderSpark('cpuSpark', [{ data: hist.cpu, color: '#38bdf8' }], 100);

  document.getElementById('memVal').textContent = `${d.memory.percent.toFixed(0)}%`;
  document.getElementById('memSub').textContent = `${fmtBytes(d.memory.used_bytes)} / ${fmtBytes(d.memory.total_bytes)}`;
  renderSpark('memSpark', [{ data: hist.mem, color: '#34d399' }], 100);

  const rootDisk = d.disks[0];
  document.getElementById('diskVal').textContent = rootDisk ? `${rootDisk.percent.toFixed(0)}%` : 'N/A';
  document.getElementById('diskSub').textContent = rootDisk ? `${fmtBytes(rootDisk.used_bytes)} / ${fmtBytes(rootDisk.total_bytes)}` : '--';
  document.getElementById('diskBar').style.width = `${rootDisk ? rootDisk.percent : 0}%`;

  document.getElementById('netRx').textContent = `↓ ${fmtBytes(d.network.rx_bytes_per_sec, true)}`;
  document.getElementById('netTx').textContent = `↑ ${fmtBytes(d.network.tx_bytes_per_sec, true)}`;
  renderSpark('netSpark', [
    { data: hist.rx, color: '#a78bfa' },
    { data: hist.tx, color: '#38bdf8' },
  ], 1024);

  document.getElementById('availMem').textContent = fmtBytes(d.memory.available_bytes);
  document.getElementById('loadAvg').textContent = `${d.cpu.load_1.toFixed(2)} / ${d.cpu.load_5.toFixed(2)} / ${d.cpu.load_15.toFixed(2)}`;
  document.getElementById('uptime').textContent = fmtUptime(d.uptime_seconds);

  document.getElementById('coresTitle').textContent = `CPU 核心分布 (${d.cpu.logical_cores} 核)`;
  document.getElementById('coresGrid').innerHTML = d.cpu.per_core.map((v, i) => `
    <div class="core-item">
      <div class="core-head"><span style="color:var(--muted)">Core ${i + 1}</span><span>${v.toFixed(1)}%</span></div>
      <div class="bar-bg"><div class="bar-fill" style="width:${v}%;background:var(--cyan);"></div></div>
    </div>
  `).join('');

  const mountHtml = d.disks.map(dk => `
    <div class="kv-row">
      <span>${dk.mountpoint} <span style="color:var(--muted)">(${dk.fstype})</span></span>
      <span>${fmtBytes(dk.used_bytes)} / ${fmtBytes(dk.total_bytes)} (${dk.percent.toFixed(0)}%)</span>
    </div>
  `).join('');
  document.getElementById('mountList').innerHTML = mountHtml;
  document.getElementById('diskDetailList').innerHTML = mountHtml;
  document.getElementById('diskIoRate').textContent = `读 ${fmtBytes(d.disk_io.read_bytes_per_sec, true)} · 写 ${fmtBytes(d.disk_io.write_bytes_per_sec, true)}`;

  const q = document.getElementById('procFilter').value.trim().toLowerCase();
  const procs = d.processes.filter(p => !q || p.name.toLowerCase().includes(q) || p.command.toLowerCase().includes(q));
  document.getElementById('procBody').innerHTML = procs.map(p => `
    <tr>
      <td>${p.pid}</td>
      <td title="${p.command.replace(/"/g, '&quot;')}">${p.name}</td>
      <td class="cyan">${p.cpu_percent.toFixed(1)}%</td>
      <td class="green">${p.memory_percent.toFixed(1)}%</td>
      <td>${fmtBytes(p.memory_bytes)}</td>
      <td><button class="btn-kill" onclick="killPid(${p.pid}, '${p.name.replace(/'/g, '')}')">结束</button></td>
    </tr>
  `).join('');

  document.getElementById('netBody').innerHTML = d.network.interfaces.map(n => `
    <tr>
      <td>${n.name}</td>
      <td class="purple">${fmtBytes(n.rx_bytes_per_sec, true)}</td>
      <td class="cyan">${fmtBytes(n.tx_bytes_per_sec, true)}</td>
      <td>${fmtBytes(n.rx_bytes_total)}</td>
      <td>${fmtBytes(n.tx_bytes_total)}</td>
    </tr>
  `).join('');
}

async function killPid(pid, name) {
  if (!confirm(`确认终止进程 ${name} (PID ${pid})？`)) return;
  const res = await fetch('/api/kill', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pid }),
  });
  const data = await res.json();
  if (!data.ok) alert(data.message);
  fetchMetrics();
}

document.querySelectorAll('.tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    ['overview', 'processes', 'disks', 'network'].forEach(v => {
      document.getElementById('view-' + v).classList.toggle('hidden', v !== btn.dataset.tab);
    });
  });
});
document.querySelectorAll('th[data-sort]').forEach(th => {
  th.addEventListener('click', () => { sortBy = th.dataset.sort; fetchMetrics(); });
});
document.getElementById('pauseBtn').addEventListener('click', () => {
  paused = !paused;
  document.getElementById('pauseBtn').textContent = paused ? '▶ 继续' : '⏸ 暂停';
});
document.getElementById('intervalSel').addEventListener('change', (e) => {
  intervalSec = Number(e.target.value) || 2;
  clearInterval(timer);
  timer = setInterval(fetchMetrics, intervalSec * 1000);
});

fetchMetrics();
timer = setInterval(fetchMetrics, intervalSec * 1000);
</script>
</body>
</html>
"""


class MonitorState:
    def __init__(self, process_limit: int) -> None:
        self.collector = SystemCollector()
        self.lock = threading.Lock()
        self.process_limit = process_limit
        self.collector.collect(process_limit=process_limit)
        time.sleep(0.2)

    def snapshot(self, sort_by: str = "cpu") -> dict:
        with self.lock:
            return asdict(self.collector.collect(process_limit=self.process_limit, sort_by=sort_by))


def make_handler(state: MonitorState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                body = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == "/api/metrics":
                qs = urllib.parse.parse_qs(parsed.query)
                sort_by = qs.get("sort", ["cpu"])[0]
                self._send_json(200, state.snapshot(sort_by=sort_by))
            else:
                self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if self.path == "/api/kill":
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    pid = int(data["pid"])
                except (ValueError, KeyError, json.JSONDecodeError):
                    self._send_json(400, {"ok": False, "message": "Invalid PID"})
                    return
                ok, msg = kill_process(pid)
                self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
            else:
                self._send_json(404, {"error": "Not found"})

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Winc System Monitor Web Server")
    parser.add_argument("--port", type=int, default=18890)
    parser.add_argument("--interval", type=int, default=2)
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    state = MonitorState(process_limit=args.limit)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    url = f"http://127.0.0.1:{args.port}"
    print(f"Winc System Monitor Web Dashboard running at: {url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Web Dashboard...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
