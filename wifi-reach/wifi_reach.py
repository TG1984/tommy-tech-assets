#!/usr/bin/env python3
"""
WiFi Reach - live WiFi signal meter + walk-around heatmap.

Run it on a laptop, open the page, walk around. No installs needed.

    python3 wifi_reach.py            # real signal from this machine's WiFi
    python3 wifi_reach.py --demo     # fake signal, to try the UI anywhere

Phones can't read WiFi strength from a browser, so phones get "phone mode":
open the LAN address the script prints, and the page measures latency,
packet loss and throughput back to the laptop as you walk.
"""
import argparse
import json
import math
import os
import platform
import random
import re
import socket
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

STATE = {"reading": None, "error": None, "source": None}
LOCK = threading.Lock()
BLOB = os.urandom(4 * 1024 * 1024)


def run(cmd, timeout=5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def pct_to_dbm(pct):
    return round(pct / 2 - 100)


# ---------------------------------------------------------------- readers

def read_linux():
    try:
        with open("/proc/net/wireless") as f:
            for line in f.readlines()[2:]:
                parts = line.split()
                if len(parts) < 4:
                    continue
                level = float(parts[3].rstrip("."))
                if level > 0:
                    level -= 256
                if level == 0:
                    continue
                iface = parts[0].rstrip(":")
                r = {"dbm": round(level), "iface": iface,
                     "ssid": run(["iwgetid", "-r"]).strip() or None}
                link = run(["iw", "dev", iface, "link"])
                m = re.search(r"tx bitrate:\s*([\d.]+)", link)
                if m:
                    r["rate"] = float(m.group(1))
                if not r["ssid"]:
                    s = re.search(r"SSID:\s*(.+)", link)
                    r["ssid"] = s.group(1).strip() if s else None
                return r
    except (FileNotFoundError, PermissionError):
        pass

    for iface in re.findall(r"Interface\s+(\S+)", run(["iw", "dev"])):
        link = run(["iw", "dev", iface, "link"])
        m = re.search(r"signal:\s*(-?\d+)", link)
        if m:
            s = re.search(r"SSID:\s*(.+)", link)
            rate = re.search(r"tx bitrate:\s*([\d.]+)", link)
            return {"dbm": int(m.group(1)), "iface": iface,
                    "ssid": s.group(1).strip() if s else None,
                    "rate": float(rate.group(1)) if rate else None}

    for line in run(["nmcli", "-t", "-f", "ACTIVE,SIGNAL,SSID", "dev", "wifi"]).splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[0] == "yes" and parts[1].isdigit():
            return {"dbm": pct_to_dbm(int(parts[1])), "ssid": parts[2] or None, "approx": True}
    return None


AIRPORT = ("/System/Library/PrivateFrameworks/Apple80211.framework/"
           "Versions/Current/Resources/airport")


def read_mac():
    # Fastest: CoreWLAN via pyobjc (pip install pyobjc-framework-CoreWLAN)
    try:
        import CoreWLAN  # type: ignore
        iface = CoreWLAN.CWWiFiClient.sharedWiFiClient().interface()
        rssi = iface.rssiValue()
        if rssi:
            return {"dbm": int(rssi), "noise": int(iface.noiseMeasurement()) or None,
                    "ssid": iface.ssid(), "rate": float(iface.transmitRate()) or None,
                    "iface": iface.interfaceName()}
    except Exception:
        pass

    # Older macOS: airport tool
    if os.path.exists(AIRPORT):
        out = run([AIRPORT, "-I"])
        m = re.search(r"agrCtlRSSI:\s*(-?\d+)", out)
        if m:
            n = re.search(r"agrCtlNoise:\s*(-?\d+)", out)
            s = re.search(r"^\s*SSID:\s*(.+)$", out, re.M)
            rate = re.search(r"lastTxRate:\s*(\d+)", out)
            return {"dbm": int(m.group(1)), "noise": int(n.group(1)) if n else None,
                    "ssid": s.group(1).strip() if s else None,
                    "rate": float(rate.group(1)) if rate else None}

    # Any macOS: system_profiler (slow, ~1-3s per read)
    out = run(["system_profiler", "SPAirPortDataType"], timeout=15)
    m = re.search(r"Current Network Information:\s*\n\s*(.+?):\s*\n(.*?)(?:Other Local Wi-Fi Networks:|\Z)",
                  out, re.S)
    if m:
        sig = re.search(r"Signal / Noise:\s*(-?\d+) dBm / (-?\d+) dBm", m.group(2))
        rate = re.search(r"Transmit Rate:\s*(\d+)", m.group(2))
        if sig:
            ssid = m.group(1).strip()
            return {"dbm": int(sig.group(1)), "noise": int(sig.group(2)),
                    "ssid": None if ssid.startswith("<") else ssid,
                    "rate": float(rate.group(1)) if rate else None}
    return None


def read_windows():
    out = run(["netsh", "wlan", "show", "interfaces"])
    rssi = re.search(r"^\s*Rssi\s*:\s*(-?\d+)", out, re.M)
    sig = re.search(r"^\s*Signal\s*:\s*(\d+)\s*%", out, re.M)
    ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    rate = re.search(r"^\s*Receive rate \(Mbps\)\s*:\s*([\d.]+)", out, re.M)
    if rssi or sig:
        return {"dbm": int(rssi.group(1)) if rssi else pct_to_dbm(int(sig.group(1))),
                "pct": int(sig.group(1)) if sig else None,
                "ssid": ssid.group(1).strip() if ssid else None,
                "rate": float(rate.group(1)) if rate else None,
                "approx": not rssi}
    return None


class Demo:
    """Fake signal that drifts like someone walking away and back."""
    def __init__(self):
        self.t0 = time.time()

    def __call__(self):
        t = time.time() - self.t0
        base = -52 - 22 * (0.5 - 0.5 * math.cos(t / 9)) - 8 * max(0, math.sin(t / 23))
        return {"dbm": round(base + random.gauss(0, 1.8)), "noise": -92,
                "ssid": "Demo-WiFi", "rate": round(max(6, 866 * (base + 90) / 40))}


def pick_reader(demo):
    if demo:
        return Demo(), "demo"
    system = platform.system()
    return {"Linux": (read_linux, "linux"),
            "Darwin": (read_mac, "macos"),
            "Windows": (read_windows, "windows")}.get(system, (lambda: None, system.lower()))


def sampler(reader, interval):
    misses = 0
    while True:
        try:
            r = reader()
        except Exception as e:  # keep sampling no matter what
            r, err = None, str(e)
        else:
            err = None
        with LOCK:
            if r and r.get("dbm") is not None:
                r = {k: v for k, v in r.items() if v is not None}
                r["ts"] = time.time()
                if r.get("noise"):
                    r["snr"] = r["dbm"] - r["noise"]
                STATE["reading"], STATE["error"], misses = r, None, 0
            else:
                misses += 1
                if misses >= 3:
                    STATE["reading"] = None
                    STATE["error"] = err or "No WiFi connection found on this machine."
        time.sleep(interval)


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            self.send(200, PAGE.encode(), "text/html; charset=utf-8")
        elif url.path == "/api/signal":
            with LOCK:
                body = json.dumps(STATE).encode()
            self.send(200, body, "application/json")
        elif url.path == "/api/ping":
            self.send(200, b"ok", "text/plain")
        elif url.path == "/api/blob":
            kb = int(parse_qs(url.query).get("kb", ["512"])[0])
            kb = max(16, min(kb, len(BLOB) // 1024))
            self.send(200, BLOB[: kb * 1024], "application/octet-stream")
        else:
            self.send(404, b"not found", "text/plain")


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="Live WiFi signal meter and heatmap.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--interval", type=float, default=0.5, help="seconds between reads")
    ap.add_argument("--demo", action="store_true", help="simulate a signal")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    reader, source = pick_reader(args.demo)
    STATE["source"] = source
    threading.Thread(target=sampler, args=(reader, args.interval), daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    local = f"http://localhost:{args.port}"
    ip = lan_ip()
    print(f"\n  WiFi Reach is running ({source})\n")
    print(f"  This computer:  {local}")
    if ip:
        print(f"  Phone (same WiFi):  http://{ip}:{args.port}")
    print("\n  Ctrl+C to stop.\n")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(local)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")


PAGE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>WiFi Reach</title>
<style>
:root{
  --bg:#f6f6f4; --card:#ffffff; --ink:#1b1b1a; --muted:#6c6c68; --line:#e4e4e0;
  --chip:#efefec; --accent:#1b1b1a; --accent-ink:#fff;
}
@media (prefers-color-scheme: dark){
  :root{ --bg:#121212; --card:#1c1c1b; --ink:#f1f1ee; --muted:#9a9a95; --line:#2c2c2a;
         --chip:#262624; --accent:#f1f1ee; --accent-ink:#121212; }
}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:20px 16px 40px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:16px}
h1{font-size:20px;margin:0;letter-spacing:-.01em}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:0 0 10px;font-weight:600}
.seg{display:inline-flex;background:var(--chip);border-radius:999px;padding:3px}
.seg button{border:0;background:transparent;color:var(--muted);padding:6px 14px;border-radius:999px;font:inherit;font-size:13px;cursor:pointer}
.seg button.on{background:var(--card);color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.12)}
.grid{display:grid;grid-template-columns:360px 1fr;gap:16px}
@media (max-width:860px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
.meter{display:flex;flex-direction:column;align-items:center;text-align:center;padding:8px 0 4px}
.ring{position:relative;width:220px;height:220px}
.ring svg{width:100%;height:100%;transform:rotate(135deg)}
.ring .val{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center}
.big{font-size:58px;font-weight:700;letter-spacing:-.03em;line-height:1;font-variant-numeric:tabular-nums}
.unit{color:var(--muted);font-size:14px;margin-top:4px}
.label{font-weight:700;font-size:18px;margin-top:6px}
.facts{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:14px}
.fact{background:var(--chip);border-radius:10px;padding:8px 10px}
.fact b{display:block;font-size:16px;font-variant-numeric:tabular-nums}
.fact span{font-size:12px;color:var(--muted)}
.chart{width:100%;height:150px;display:block}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.btn{border:1px solid var(--line);background:var(--card);color:var(--ink);font:inherit;font-size:13px;
  padding:7px 12px;border-radius:9px;cursor:pointer}
.btn.primary{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.btn:active{transform:translateY(1px)}
.mapbox{position:relative;margin-top:12px;border-radius:10px;overflow:hidden;border:1px solid var(--line);
  background:var(--chip);touch-action:manipulation}
#map{display:block;width:100%;cursor:crosshair}
.hint{color:var(--muted);font-size:13px;margin:8px 0 0}
.legend{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted);margin-top:10px}
.legend i{flex:1;height:8px;border-radius:4px;background:linear-gradient(90deg,#e5484d,#f07a2b,#f5a524,#7cc464,#30a46c)}
.err{display:none;background:#e5484d1a;border:1px solid #e5484d55;color:var(--ink);border-radius:10px;padding:10px 12px;margin-bottom:16px;font-size:14px}
.toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:var(--accent);color:var(--accent-ink);
  padding:9px 14px;border-radius:10px;font-size:14px;opacity:0;transition:opacity .2s;pointer-events:none}
.toast.on{opacity:1}
input[type=file]{display:none}
.stack>*+*{margin-top:16px}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>WiFi Reach</h1>
    <div class="seg" id="modeSeg">
      <button data-mode="sensor">Signal (laptop)</button>
      <button data-mode="phone">Latency (phone)</button>
    </div>
  </header>

  <div class="err" id="err"></div>

  <div class="grid">
    <div class="stack">
      <div class="card">
        <div class="meter">
          <div class="ring">
            <svg viewBox="0 0 100 100">
              <circle cx="50" cy="50" r="42" fill="none" stroke="var(--chip)" stroke-width="8"
                stroke-dasharray="197.9 263.9" stroke-linecap="round"/>
              <circle id="arc" cx="50" cy="50" r="42" fill="none" stroke="#30a46c" stroke-width="8"
                stroke-dasharray="0 263.9" stroke-linecap="round" style="transition:stroke-dasharray .4s,stroke .4s"/>
            </svg>
            <div class="val">
              <div class="big" id="big">--</div>
              <div class="unit" id="unit">waiting</div>
              <div class="label" id="label">&nbsp;</div>
            </div>
          </div>
        </div>
        <div class="facts" id="facts"></div>
      </div>

      <div class="card">
        <h2>Last 2 minutes</h2>
        <canvas class="chart" id="chart"></canvas>
        <div class="row" style="margin-top:10px">
          <button class="btn" id="soundBtn">Sound: off</button>
          <button class="btn" id="speedBtn" style="display:none">Speed test</button>
        </div>
        <p class="hint" id="soundHint">Sound beeps faster and higher as signal gets stronger. Walk without looking.</p>
      </div>
    </div>

    <div class="card">
      <div class="row" style="justify-content:space-between">
        <h2 style="margin:0">Coverage map</h2>
        <div class="row">
          <label class="btn" for="planFile">Floor plan</label>
          <input type="file" id="planFile" accept="image/*">
          <button class="btn" id="undoBtn">Undo</button>
          <button class="btn" id="clearBtn">Clear</button>
          <button class="btn" id="csvBtn">CSV</button>
          <button class="btn primary" id="pngBtn">Save image</button>
        </div>
      </div>
      <div class="mapbox"><canvas id="map"></canvas></div>
      <p class="hint" id="mapHint">Stand somewhere, wait a second, then tap where you are on the map. Repeat around the space.</p>
      <div class="legend"><span>Dead</span><i></i><span>Excellent</span></div>
    </div>
  </div>
</div>
<div class="toast" id="toast"></div>

<script>
const $ = s => document.querySelector(s);
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const LOCAL = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname);
const store = {
  get(k){ try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v){ try { localStorage.setItem(k, JSON.stringify(v)); return true; } catch { return false; } }
};

let mode = new URLSearchParams(location.search).get('mode') || (LOCAL ? 'sensor' : 'phone');
let hist = [];            // {t, score, value, unit}
let latest = null;
let session = {best: null, worst: null};
const HIST_MS = 120000;

/* ---------- scoring ---------- */
const dbmScore = d => clamp((d + 90) / 50);              // -40 => 1, -90 => 0
function grade(s){
  if (s >= .8) return ['Excellent', '#30a46c'];
  if (s >= .6) return ['Good', '#7cc464'];
  if (s >= .44) return ['Fair', '#f5a524'];
  if (s >= .3) return ['Weak', '#f07a2b'];
  return ['Dead zone', '#e5484d'];
}
const STOPS = [[0,[229,72,77]],[.3,[240,122,43]],[.5,[245,165,36]],[.7,[124,196,100]],[1,[48,164,108]]];
function rgb(s){
  s = clamp(s);
  for (let i = 1; i < STOPS.length; i++) {
    const [p1, c1] = STOPS[i], [p0, c0] = STOPS[i-1];
    if (s <= p1) { const t = (s - p0) / (p1 - p0); return c0.map((c, j) => Math.round(c + (c1[j] - c) * t)); }
  }
  return STOPS[STOPS.length-1][1];
}

/* ---------- UI ---------- */
function toast(msg){ const t = $('#toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), 2200); }
function showError(msg){ const e = $('#err'); e.style.display = msg ? 'block' : 'none'; e.textContent = msg || ''; }
function fact(v, k){ return `<div class="fact"><b>${v}</b><span>${k}</span></div>`; }

function push(sample){
  sample.t = Date.now();
  latest = sample;
  hist.push(sample);
  while (hist.length && hist[0].t < sample.t - HIST_MS) hist.shift();
  if (sample.value != null) {
    if (!session.best || sample.score > session.best.score) session.best = sample;
    if (!session.worst || sample.score < session.worst.score) session.worst = sample;
  }
  render();
}

function render(){
  const s = latest; if (!s) return;
  const [name, col] = grade(s.score);
  $('#big').textContent = s.value == null ? '--' : s.value;
  $('#unit').textContent = s.unit;
  $('#label').textContent = name; $('#label').style.color = col;
  $('#arc').setAttribute('stroke-dasharray', `${(197.9 * s.score).toFixed(1)} 263.9`);
  $('#arc').setAttribute('stroke', col);
  const i = s.info || {}, f = [];
  const fmt = x => x ? `${x.value} ${x.unit}` : '--';
  if (mode === 'sensor') {
    f.push(fact(i.ssid || 'hidden', 'Network'));
    f.push(fact(i.snr != null ? `${i.snr} dB` : (i.pct != null ? `${i.pct}%` : '--'), i.snr != null ? 'Signal to noise' : 'Signal'));
    f.push(fact(i.rate ? `${Math.round(i.rate)} Mbps` : '--', 'Link rate'));
    f.push(fact(i.approx ? 'estimated' : (i.source || '--'), 'Source'));
  } else {
    f.push(fact(i.loss != null ? `${Math.round(i.loss * 100)}%` : '--', 'Packet loss'));
    f.push(fact(i.jitter != null ? `${Math.round(i.jitter)} ms` : '--', 'Jitter'));
    f.push(fact(speed.mbps != null ? `${speed.mbps.toFixed(1)} Mbps` : '--', 'Throughput'));
    f.push(fact(speed.running ? 'testing…' : 'every 15s', 'Speed test'));
  }
  f.push(fact(fmt(session.best), 'Best this session'));
  f.push(fact(fmt(session.worst), 'Worst this session'));
  $('#facts').innerHTML = f.join('');
  drawChart();
}

/* ---------- chart ---------- */
function fitCanvas(c){
  const dpr = devicePixelRatio || 1, r = c.getBoundingClientRect();
  if (c.width !== Math.round(r.width * dpr) || c.height !== Math.round(r.height * dpr)) {
    c.width = Math.round(r.width * dpr); c.height = Math.round(r.height * dpr);
  }
  return dpr;
}
function drawChart(){
  const c = $('#chart'), dpr = fitCanvas(c), x = c.getContext('2d'), W = c.width, H = c.height;
  const css = getComputedStyle(document.documentElement);
  x.clearRect(0, 0, W, H);
  x.font = `${11 * dpr}px sans-serif`; x.textBaseline = 'middle';
  [[.8,'Excellent'],[.6,'Good'],[.44,'Fair'],[.3,'Weak']].forEach(([s, n]) => {
    const y = H - s * H;
    x.strokeStyle = css.getPropertyValue('--line'); x.lineWidth = dpr;
    x.beginPath(); x.moveTo(0, y); x.lineTo(W, y); x.stroke();
    x.fillStyle = css.getPropertyValue('--muted'); x.fillText(n, 4 * dpr, y - 8 * dpr);
  });
  if (hist.length < 2) return;
  const now = Date.now(), px = t => W - (now - t) / HIST_MS * W, py = s => H - s * (H - 4 * dpr) - 2 * dpr;
  x.lineWidth = 2.5 * dpr; x.lineJoin = x.lineCap = 'round';
  for (let i = 1; i < hist.length; i++) {
    const a = hist[i-1], b = hist[i];
    x.strokeStyle = `rgb(${rgb((a.score + b.score) / 2)})`;
    x.beginPath(); x.moveTo(px(a.t), py(a.score)); x.lineTo(px(b.t), py(b.score)); x.stroke();
  }
}

/* ---------- sensor mode (laptop reads its own WiFi) ---------- */
let lastTs = 0, timer = null;
async function pollSensor(){
  try {
    const j = await (await fetch('/api/signal', {cache: 'no-store'})).json();
    if (j.reading) {
      showError(null);
      if (j.reading.ts !== lastTs) {
        lastTs = j.reading.ts;
        push({value: j.reading.dbm, unit: 'dBm', score: dbmScore(j.reading.dbm), info: {...j.reading, source: j.source}});
      }
    } else if (j.error) {
      showError(j.error + ' Use "Latency (phone)" mode, or run with --demo to try it out.');
    }
  } catch { showError('Lost contact with the WiFi Reach server. Is the script still running?'); push({value: null, unit: 'dBm', score: 0, info: {}}); }
  if (mode === 'sensor') timer = setTimeout(pollSensor, 500);
}

/* ---------- phone mode (latency/loss/throughput back to laptop) ---------- */
let rtts = [];
const speed = {mbps: null, running: false, last: 0};
async function timed(url, ms){
  const c = new AbortController(), to = setTimeout(() => c.abort(), ms), t = performance.now();
  try { const r = await fetch(url, {cache: 'no-store', signal: c.signal}); await r.arrayBuffer(); return performance.now() - t; }
  catch { return null; } finally { clearTimeout(to); }
}
async function speedTest(){
  if (speed.running) return;
  speed.running = true; render();
  const kb = 1024, ms = await timed(`/api/blob?kb=${kb}&r=${Math.random()}`, 12000);
  speed.mbps = ms == null ? 0 : (kb * 8 / 1024) / (ms / 1000);
  speed.running = false; speed.last = Date.now(); render();
}
async function pollPhone(){
  const r = await timed(`/api/ping?r=${Math.random()}`, 2000);
  rtts.push(r); if (rtts.length > 10) rtts.shift();
  const ok = rtts.filter(v => v != null), sorted = [...ok].sort((a, b) => a - b);
  const loss = 1 - ok.length / rtts.length;
  const med = sorted.length ? sorted[sorted.length >> 1] : null;
  let jitter = null;
  if (ok.length > 1) { jitter = 0; for (let i = 1; i < ok.length; i++) jitter += Math.abs(ok[i] - ok[i-1]); jitter /= ok.length - 1; }
  const score = med == null ? 0 : clamp(1 - (med - 8) / 192) * (1 - loss);
  showError(r == null && !ok.length ? 'No replies from the laptop. You are out of range, or the script stopped.' : null);
  push({value: med == null ? null : Math.round(med), unit: 'ms', score, info: {loss, jitter}});
  if (Date.now() - speed.last > 15000 && loss < .5) speedTest();
  if (mode === 'phone') timer = setTimeout(pollPhone, 1000);
}

function setMode(m){
  mode = m; clearTimeout(timer); hist = []; latest = null; rtts = []; session = {best: null, worst: null};
  document.querySelectorAll('#modeSeg button').forEach(b => b.classList.toggle('on', b.dataset.mode === m));
  $('#speedBtn').style.display = m === 'phone' ? '' : 'none';
  $('#big').textContent = '--'; $('#unit').textContent = 'waiting'; $('#facts').innerHTML = '';
  showError(m === 'phone' && LOCAL ? 'Phone mode measures the link back to this computer. Open the "Phone" address the script printed on your phone instead.' : null);
  drawChart();
  m === 'sensor' ? pollSensor() : pollPhone();
}
document.querySelectorAll('#modeSeg button').forEach(b => b.onclick = () => setMode(b.dataset.mode));
$('#speedBtn').onclick = speedTest;

/* ---------- sound ---------- */
let ac = null, soundOn = false, tickH = null;
function beep(f){
  const o = ac.createOscillator(), g = ac.createGain(), t = ac.currentTime;
  o.type = 'sine'; o.frequency.value = f;
  g.gain.setValueAtTime(.0001, t); g.gain.exponentialRampToValueAtTime(.25, t + .01); g.gain.exponentialRampToValueAtTime(.0001, t + .09);
  o.connect(g).connect(ac.destination); o.start(t); o.stop(t + .1);
}
function tick(){
  if (!soundOn) return;
  const s = latest ? latest.score : 0;
  beep(260 + 900 * s);
  tickH = setTimeout(tick, 1150 - 950 * s);
}
$('#soundBtn').onclick = () => {
  ac = ac || new (window.AudioContext || window.webkitAudioContext)();
  ac.resume(); soundOn = !soundOn; $('#soundBtn').textContent = `Sound: ${soundOn ? 'on' : 'off'}`;
  clearTimeout(tickH); if (soundOn) tick();
};

/* ---------- coverage map ---------- */
const map = $('#map'), mx = map.getContext('2d');
let data = store.get('wifireach') || {points: [], plan: null};
let planImg = null;

function save(){ if (!store.set('wifireach', data)) toast('Too big to remember after refresh. Save the image.'); }
function loadPlan(){
  if (!data.plan) { planImg = null; sizeMap(); return; }
  const img = new Image(); img.onload = () => { planImg = img; sizeMap(); }; img.src = data.plan;
}
function sizeMap(){
  const w = map.parentElement.clientWidth, aspect = planImg ? planImg.height / planImg.width : .62;
  map.style.height = `${Math.round(w * aspect)}px`;
  drawMap();
}
function drawMap(){
  const dpr = fitCanvas(map), W = map.width, H = map.height;
  const css = getComputedStyle(document.documentElement);
  mx.clearRect(0, 0, W, H);
  if (planImg) mx.drawImage(planImg, 0, 0, W, H);
  else {
    mx.strokeStyle = css.getPropertyValue('--line'); mx.lineWidth = dpr;
    const step = 40 * dpr;
    for (let x = step; x < W; x += step) { mx.beginPath(); mx.moveTo(x, 0); mx.lineTo(x, H); mx.stroke(); }
    for (let y = step; y < H; y += step) { mx.beginPath(); mx.moveTo(0, y); mx.lineTo(W, y); mx.stroke(); }
    if (!data.points.length) {
      mx.fillStyle = css.getPropertyValue('--muted'); mx.font = `${14 * dpr}px sans-serif`; mx.textAlign = 'center';
      mx.fillText('Upload a floor plan, or just use the grid', W / 2, H / 2);
      mx.textAlign = 'start';
    }
  }
  const pts = data.points;
  if (pts.length) {
    // inverse-distance heatmap, faded where nothing was measured
    const gw = Math.max(2, Math.round(W / (6 * dpr))), gh = Math.max(2, Math.round(H / (6 * dpr))), ar = H / W;
    const off = document.createElement('canvas'); off.width = gw; off.height = gh;
    const ox = off.getContext('2d'), img = ox.createImageData(gw, gh);
    for (let y = 0; y < gh; y++) for (let x = 0; x < gw; x++) {
      const nx = (x + .5) / gw, ny = (y + .5) / gh * ar;
      let ws = 0, vs = 0, dmin = 1e9;
      for (const p of pts) {
        const dx = nx - p.x, dy = ny - p.y * ar, d2 = dx * dx + dy * dy + 1e-6, w = 1 / (d2 * d2);
        ws += w; vs += w * p.score; if (d2 < dmin) dmin = d2;
      }
      const c = rgb(vs / ws), a = clamp(1 - Math.sqrt(dmin) / .22) * .62, i = (y * gw + x) * 4;
      img.data[i] = c[0]; img.data[i+1] = c[1]; img.data[i+2] = c[2]; img.data[i+3] = a * 255;
    }
    ox.putImageData(img, 0, 0);
    mx.imageSmoothingEnabled = true; mx.drawImage(off, 0, 0, W, H);
    mx.font = `600 ${11 * dpr}px sans-serif`; mx.textAlign = 'center'; mx.textBaseline = 'middle';
    for (const p of pts) {
      const x = p.x * W, y = p.y * H;
      mx.beginPath(); mx.arc(x, y, 7 * dpr, 0, Math.PI * 2);
      mx.fillStyle = `rgb(${rgb(p.score)})`; mx.fill();
      mx.lineWidth = 2 * dpr; mx.strokeStyle = '#fff'; mx.stroke();
      const t = p.value == null ? '×' : `${p.value}`;
      mx.lineWidth = 3 * dpr; mx.strokeStyle = 'rgba(0,0,0,.55)'; mx.strokeText(t, x, y - 16 * dpr);
      mx.fillStyle = '#fff'; mx.fillText(t, x, y - 16 * dpr);
    }
    mx.textAlign = 'start'; mx.textBaseline = 'alphabetic';
  }
}
map.addEventListener('click', e => {
  const recent = hist.filter(h => h.t > Date.now() - 3000);
  if (!recent.length) return toast('No live reading yet. Give it a second.');
  const r = map.getBoundingClientRect();
  const vals = recent.filter(h => h.value != null);
  const p = {
    x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height,
    score: recent.reduce((a, h) => a + h.score, 0) / recent.length,
    value: vals.length ? Math.round(vals.reduce((a, h) => a + h.value, 0) / vals.length) : null,
    unit: latest.unit, t: new Date().toISOString()
  };
  data.points.push(p); save(); drawMap();
  toast(`Marked: ${p.value ?? 'no signal'} ${p.unit} · ${grade(p.score)[0]}`);
});
$('#undoBtn').onclick = () => { data.points.pop(); save(); drawMap(); };
$('#clearBtn').onclick = () => { if (data.points.length && !confirm('Clear all marked points?')) return; data.points = []; save(); drawMap(); };
$('#planFile').onchange = e => {
  const f = e.target.files[0]; if (!f) return;
  const img = new Image(); img.onload = () => {
    const k = Math.min(1, 1600 / Math.max(img.width, img.height)), c = document.createElement('canvas');
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    data.plan = c.toDataURL('image/jpeg', .82);
    if (data.points.length && confirm('New floor plan. Clear the old points?')) data.points = [];
    save(); loadPlan(); URL.revokeObjectURL(img.src);
  };
  img.src = URL.createObjectURL(f); e.target.value = '';
};
function download(name, href){ const a = document.createElement('a'); a.href = href; a.download = name; a.click(); }
$('#csvBtn').onclick = () => {
  if (!data.points.length) return toast('Nothing marked yet.');
  const rows = [['time','x','y','value','unit','score','grade'], ...data.points.map(p => [p.t, p.x.toFixed(4), p.y.toFixed(4), p.value ?? '', p.unit, p.score.toFixed(3), grade(p.score)[0]])];
  download('wifi-reach.csv', URL.createObjectURL(new Blob([rows.map(r => r.join(',')).join('\n')], {type: 'text/csv'})));
};
$('#pngBtn').onclick = () => download('wifi-reach-map.png', map.toDataURL('image/png'));

/* ---------- go ---------- */
addEventListener('resize', () => { sizeMap(); drawChart(); });
setInterval(drawChart, 1000);
loadPlan();
setMode(mode);
</script>
</body>
</html>
'''

if __name__ == "__main__":
    main()
