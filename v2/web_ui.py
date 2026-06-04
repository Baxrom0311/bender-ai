"""
Bender Smart Home — Web UI (aiohttp)
=====================================
Run: .venv/bin/python v2/bender_v2.py  (web avto-boshlanadi)
URL: http://<Pi-IP>:8080

API:
  GET  /api/status              → ESP32 holati (LED, servo, DHT22, online)
  POST /api/led/{room}/{action} → on | off | toggle
  POST /api/servo/{room}/{action} → open | close
"""

import asyncio
import sys
from pathlib import Path

_v2_dir = str(Path(__file__).parent)
if _v2_dir not in sys.path:
    sys.path.insert(0, _v2_dir)

from aiohttp import web
from smart_home import get_smart_home, ROOMS

WEB_PORT = 8080

# ── HTML sahifa ───────────────────────────────────────────────────────────────

_HTML = """<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bender Smart Home</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: #0f0f13;
    color: #e0e0e0;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    min-height: 100vh;
    padding: 20px;
  }
  h1 { color: #7eb8f7; font-size: 1.4rem; margin-bottom: 20px; text-align: center; }
  .status-bar {
    display: flex; justify-content: center; align-items: center; gap: 12px;
    margin-bottom: 24px; font-size: 0.85rem;
  }
  .dot { width: 10px; height: 10px; border-radius: 50%; background: #555; }
  .dot.online { background: #4caf50; box-shadow: 0 0 6px #4caf50; }
  .sensor { color: #aaa; }
  .sensor span { color: #7eb8f7; font-weight: 600; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 14px; }
  .card {
    background: #1a1a24;
    border: 1px solid #2a2a3a;
    border-radius: 14px;
    padding: 18px 14px;
    text-align: center;
  }
  .card h3 { font-size: 0.9rem; color: #888; margin-bottom: 14px; }
  .btn {
    width: 100%; padding: 10px;
    border: none; border-radius: 8px;
    font-size: 0.9rem; font-weight: 600;
    cursor: pointer; transition: all 0.15s;
    margin: 4px 0;
  }
  .btn-on  { background: #1e3a1e; color: #4caf50; border: 1px solid #2e5a2e; }
  .btn-off { background: #3a1e1e; color: #f44336; border: 1px solid #5a2e2e; }
  .btn-open  { background: #1e2e3a; color: #2196f3; border: 1px solid #2e4a5a; }
  .btn-close { background: #2a2a2a; color: #888;    border: 1px solid #3a3a3a; }
  .btn:hover { filter: brightness(1.3); transform: scale(1.02); }
  .btn:active { transform: scale(0.98); }
  .btn.active-on  { background: #2e5a2e; color: #8bc34a; border-color: #4caf50; }
  .btn.active-off { background: #5a2e2e; color: #f44336; }
  .section-title {
    color: #555; font-size: 0.75rem; text-transform: uppercase;
    letter-spacing: 1px; margin: 20px 0 10px; text-align: center;
  }
  .all-btn {
    display: flex; gap: 10px; justify-content: center; margin-bottom: 20px;
  }
  .all-btn .btn { width: auto; padding: 10px 24px; }
  #log {
    margin-top: 20px;
    background: #1a1a24;
    border: 1px solid #2a2a3a;
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 0.78rem;
    color: #666;
    max-height: 80px;
    overflow-y: auto;
  }
</style>
</head>
<body>
<h1>🏠 Bender Smart Home</h1>

<div class="status-bar">
  <div class="dot" id="esp-dot"></div>
  <span id="esp-label">ESP32 tekshirilmoqda...</span>
  <span class="sensor">🌡 <span id="temp">--</span>°C</span>
  <span class="sensor">💧 <span id="hum">--</span>%</span>
</div>

<div class="all-btn">
  <button class="btn btn-on"  onclick="ledAll('on')">💡 Hammasini yoq</button>
  <button class="btn btn-off" onclick="ledAll('off')">🌑 Hammasini o'chir</button>
</div>

<p class="section-title">Chiroqlar</p>
<div class="grid" id="led-grid"></div>

<p class="section-title">Eshiklar</p>
<div class="grid" id="servo-grid"></div>

<div id="log">Tayyor.</div>

<script>
const ROOMS = {
  pastki:  { label: 'Pastdagi', hasServo: true  },
  pianina: { label: 'Pianina',  hasServo: false },
  shkaf:   { label: 'Shkaf',    hasServo: false },
};

function log(msg) {
  const el = document.getElementById('log');
  const t = new Date().toLocaleTimeString('uz');
  el.textContent = `[${t}] ${msg}`;
}

async function api(path) {
  try {
    const r = await fetch(path, { method: 'POST' });
    const d = await r.json();
    if (d.ok) log(d.msg || 'OK');
    else log('Xato: ' + (d.error || '?'));
    refresh();
  } catch(e) { log('Server bilan ulanish xatosi'); }
}

function ledAll(action) { api('/api/led/all/' + action); }

async function refresh() {
  try {
    const r = await fetch('/api/status');
    const d = await r.json();

    const dot = document.getElementById('esp-dot');
    const lbl = document.getElementById('esp-label');
    dot.className = 'dot ' + (d.online ? 'online' : '');
    lbl.textContent = d.online ? 'ESP32 online' : 'ESP32 oflayn';

    document.getElementById('temp').textContent = d.temp ?? '--';
    document.getElementById('hum').textContent  = d.hum  ?? '--';

    // LED cards
    const lg = document.getElementById('led-grid');
    lg.innerHTML = '';
    for (const [room, info] of Object.entries(ROOMS)) {
      const on = d.leds[room] === 'on';
      lg.innerHTML += `
        <div class="card">
          <h3>${info.label}</h3>
          <button class="btn btn-on ${on ? 'active-on' : ''}"
                  onclick="api('/api/led/${room}/on')">Yoq</button>
          <button class="btn btn-off ${!on ? 'active-off' : ''}"
                  onclick="api('/api/led/${room}/off')">O'chir</button>
        </div>`;
    }

    // Servo cards
    const sg = document.getElementById('servo-grid');
    sg.innerHTML = '';
    for (const [room, info] of Object.entries(ROOMS)) {
      if (!info.hasServo) continue;
      const open = d.servos[room] === 'open';
      sg.innerHTML += `
        <div class="card">
          <h3>${info.label} eshigi</h3>
          <button class="btn btn-open  ${open  ? 'active-on'  : ''}"
                  onclick="api('/api/servo/${room}/open')">Och</button>
          <button class="btn btn-close ${!open ? 'active-off' : ''}"
                  onclick="api('/api/servo/${room}/close')">Yop</button>
        </div>`;
    }
  } catch(e) {}
}

refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>
"""

# ── API handlers ──────────────────────────────────────────────────────────────

async def handle_index(request):
    return web.Response(text=_HTML, content_type="text/html")


async def handle_status(request):
    sh = get_smart_home()
    state = sh.get_state()
    dht = state.get("dht22", {})
    return web.json_response({
        "online": state.get("online", False),
        "leds":   state.get("led", {}),
        "servos": state.get("servo", {}),
        "temp":   dht.get("temp"),
        "hum":    dht.get("hum"),
    })


async def handle_led(request):
    room   = request.match_info["room"]
    action = request.match_info["action"]
    if action not in ("on", "off", "toggle"):
        return web.json_response({"ok": False, "error": "noto'g'ri action"}, status=400)
    sh = get_smart_home()
    if not sh._ok:
        return web.json_response({"ok": False, "error": "MQTT ulanmagan"}, status=503)
    sh.led(room, action)
    room_names = {"pastki": "Pastdagi", "pianina": "Pianina", "shkaf": "Shkaf", "all": "Hamma"}
    return web.json_response({"ok": True, "msg": f"{room_names.get(room, room)} chiroq → {action}"})


async def handle_servo(request):
    room   = request.match_info["room"]
    action = request.match_info["action"]
    if action not in ("open", "close"):
        return web.json_response({"ok": False, "error": "noto'g'ri action"}, status=400)
    sh = get_smart_home()
    if not sh._ok:
        return web.json_response({"ok": False, "error": "MQTT ulanmagan"}, status=503)
    sh.servo(room, action)
    room_names = {"pastki": "Pastdagi"}
    act_names  = {"open": "ochildi", "close": "yopildi"}
    return web.json_response({"ok": True, "msg": f"{room_names.get(room, room)} eshik → {act_names.get(action, action)}"})


# ── Server yaratish ───────────────────────────────────────────────────────────

def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/",                           handle_index)
    app.router.add_get("/api/status",                 handle_status)
    app.router.add_post("/api/led/{room}/{action}",   handle_led)
    app.router.add_post("/api/servo/{room}/{action}", handle_servo)
    return app


async def start_web(host: str = "0.0.0.0", port: int = WEB_PORT):
    app = create_app()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    import socket
    ip = socket.gethostbyname(socket.gethostname())
    print(f"[web_ui] http://{ip}:{port}  |  http://localhost:{port}")
    return runner
