"""
Bender Smart Home — Web UI (aiohttp)
URL: http://<Pi-IP>:8080

API:
  GET  /                          → HTML dashboard
  WS   /ws                        → real-time holat (WebSocket)
  GET  /api/status                → joriy holat JSON
  POST /api/voice/start           → ovoz yozishni boshlash
  POST /api/voice/stop            → ovoz yozishni to'xtatish
  POST /api/music/play            → {"query":"..."} qo'shiq qo'yish
  POST /api/music/stop            → musiqa to'xtatish
  POST /api/led/{room}/{action}   → on | off | toggle
  POST /api/servo/{room}/{action} → open | close
"""

import sys
import json
from pathlib import Path

_v2_dir = str(Path(__file__).parent)
if _v2_dir not in sys.path:
    sys.path.insert(0, _v2_dir)

from aiohttp import web, WSMsgType
import shared_state as ss
from smart_home import get_smart_home

WEB_PORT = 8080

# ── HTML ──────────────────────────────────────────────────────────────────────

_HTML = r"""<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bender</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d0d12;color:#dde;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;padding:16px;max-width:520px;margin:0 auto}
h1{color:#7eb8f7;font-size:1.2rem;margin-bottom:12px;text-align:center}

/* Status bar */
.sbar{display:flex;align-items:center;gap:10px;background:#141420;border-radius:10px;padding:10px 14px;margin-bottom:12px;font-size:.82rem}
.dot{width:9px;height:9px;border-radius:50%;background:#333;flex-shrink:0}
.dot.on{background:#4caf50;box-shadow:0 0 5px #4caf50}
.sbar .sensor{color:#888;margin-left:auto}
.sbar .sensor b{color:#7eb8f7}

/* Section */
.sec{background:#141420;border:1px solid #1e1e30;border-radius:12px;padding:14px;margin-bottom:12px}
.sec h2{font-size:.78rem;color:#556;text-transform:uppercase;letter-spacing:1px;margin-bottom:12px}

/* Ovoz */
.voice-status{
  text-align:center;padding:10px;border-radius:8px;margin-bottom:10px;
  font-size:.85rem;background:#0f0f1a;border:1px solid #1e1e30;
  min-height:36px;color:#666;
}
.voice-status.recording{border-color:#f44336;color:#f44336}
.voice-status.thinking{border-color:#2196f3;color:#2196f3}
.voice-status.playing{border-color:#4caf50;color:#4caf50}
.speech-box{background:#0a0a14;border-radius:8px;padding:8px 10px;font-size:.82rem;margin-bottom:6px;min-height:32px;color:#aaa}
.speech-box .label{font-size:.72rem;color:#444;margin-bottom:3px}
.speech-box .text{color:#ccc}

/* Buttons */
.row{display:flex;gap:8px;margin-bottom:8px}
.btn{flex:1;padding:10px 8px;border:none;border-radius:9px;font-size:.85rem;font-weight:600;cursor:pointer;transition:all.15s}
.btn:active{transform:scale(.97)}
.btn-green{background:#1a2e1a;color:#66bb6a;border:1px solid #2e5a2e}
.btn-red  {background:#2e1a1a;color:#ef5350;border:1px solid #5a2e2e}
.btn-blue {background:#1a2030;color:#64b5f6;border:1px solid #2e4060}
.btn-gray {background:#1e1e2a;color:#777;border:1px solid #2e2e3a}
.btn:hover{filter:brightness(1.25)}
.btn.active{filter:brightness(1.5);transform:scale(1.02)}

/* Music input */
.music-row{display:flex;gap:8px;margin-bottom:8px}
.music-row input{
  flex:1;background:#0a0a14;border:1px solid #2a2a3a;border-radius:9px;
  padding:9px 12px;color:#dde;font-size:.85rem;outline:none;
}
.music-row input:focus{border-color:#4a6a8a}
.music-now{font-size:.78rem;color:#555;text-align:center;min-height:18px}
.music-now.playing{color:#4caf50}

/* LED grid */
.led-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.led-card{background:#0f0f1a;border:1px solid #1e1e30;border-radius:10px;padding:12px;text-align:center}
.led-card h3{font-size:.78rem;color:#666;margin-bottom:8px}
.led-card .row{margin:0}
.led-card .btn{padding:8px 4px;font-size:.8rem}
.led-card.lit{border-color:#4caf5055;background:#0f1a0f}

/* Log */
#log{font-size:.73rem;color:#333;padding:4px 0;text-align:center;min-height:16px}
</style>
</head>
<body>
<h1>🏠 Bender</h1>

<!-- Status bar -->
<div class="sbar">
  <div class="dot" id="edot"></div>
  <span id="elabel">ESP32...</span>
  <span class="sensor">🌡 <b id="temp">--</b>°C &nbsp; 💧 <b id="hum">--</b>%</span>
</div>

<!-- Ovoz -->
<div class="sec">
  <h2>🎤 Ovoz boshqaruvi</h2>
  <div class="voice-status" id="vstatus">Tayyor</div>
  <div class="speech-box"><div class="label">Siz:</div><div class="text" id="stt-text">—</div></div>
  <div class="speech-box"><div class="label">Bender:</div><div class="text" id="resp-text">—</div></div>
  <div class="row">
    <button class="btn btn-green" id="btn-rec" onclick="voiceStart()">🎤 Pi mic</button>
    <button class="btn btn-red"   id="btn-stop-rec" onclick="voiceStop()" disabled>⏹ To'xtatish</button>
    <button class="btn btn-blue"  id="btn-browser-mic" onclick="browserMicToggle()">🌐 Brauzer mic</button>
  </div>
  <div class="music-row" style="margin-top:8px">
    <input id="text-cmd-input" placeholder="Buyruq yozing... (masalan: chiroqni yoq)" onkeydown="if(event.key==='Enter')sendTextCmd()">
    <button class="btn btn-blue" style="flex:0;padding:9px 14px" onclick="sendTextCmd()">→</button>
  </div>
</div>

<!-- Musiqa -->
<div class="sec">
  <h2>🎵 Musiqa</h2>
  <div class="music-row">
    <input id="music-input" placeholder="Qo'shiq nomi yoki ijrochi..." onkeydown="if(event.key==='Enter')musicPlay()">
    <button class="btn btn-blue" style="flex:0;padding:9px 14px" onclick="musicPlay()">▶</button>
  </div>
  <div class="music-now" id="music-now"></div>
  <div class="row" style="margin-top:8px">
    <button class="btn btn-gray" onclick="musicStop()">⏹ Musiqa to'xtatish</button>
  </div>
</div>

<!-- Chiroqlar -->
<div class="sec">
  <h2>💡 Chiroqlar</h2>
  <div class="row" style="margin-bottom:10px">
    <button class="btn btn-green" onclick="ledAll('on')">Hammasini yoq</button>
    <button class="btn btn-gray"  onclick="ledAll('off')">Hammasini o'chir</button>
  </div>
  <div class="led-grid" id="led-grid"></div>
</div>

<!-- Eshiklar -->
<div class="sec">
  <h2>🚪 Eshiklar</h2>
  <div class="led-grid" id="servo-grid"></div>
</div>

<div id="log"></div>

<script>
const ROOMS = {
  pastki:  {label:'Pastdagi', servo:true},
  pianina: {label:'Pianina',  servo:false},
  shkaf:   {label:'Shkaf',    servo:false},
};

let recording = false;
let browserMic = null;

function log(msg){
  document.getElementById('log').textContent = msg;
  setTimeout(()=>document.getElementById('log').textContent='', 3000);
}

async function api(path, body){
  try{
    const r = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):null});
    const d = await r.json();
    if(!d.ok) log('Xato: '+(d.error||'?'));
    return d;
  }catch(e){log('Server xatosi'); return {ok:false};}
}

function voiceStart(){
  if(recording) return;
  api('/api/voice/start');
}
function voiceStop(){
  if(!recording) return;
  api('/api/voice/stop');
}

async function sendTextCmd(){
  const inp = document.getElementById('text-cmd-input');
  const text = inp.value.trim();
  if(!text) return;
  inp.value = '';
  log('Yuborildi: '+text);
  await api('/api/text', {text});
}

function browserMicToggle(){
  const btn = document.getElementById('btn-browser-mic');
  if(browserMic){
    browserMic.stop();
    browserMic = null;
    btn.textContent = '🌐 Brauzer mic';
    btn.classList.remove('active');
    return;
  }
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if(!SpeechRecognition){ log('Brauzer Speech API qo\'llab-quvvatlamaydi'); return; }
  browserMic = new SpeechRecognition();
  browserMic.lang = 'uz-UZ';
  browserMic.interimResults = false;
  browserMic.continuous = false;
  browserMic.onstart = () => {
    btn.textContent = '🔴 Tinglayabdi...';
    btn.classList.add('active');
    document.getElementById('vstatus').textContent = '🌐 Brauzer mikrofon...';
    document.getElementById('vstatus').className = 'voice-status recording';
  };
  browserMic.onresult = (e) => {
    const text = e.results[0][0].transcript;
    log('Tanildi: '+text);
    api('/api/text', {text});
  };
  browserMic.onerror = (e) => { log('Mic xato: '+e.error); };
  browserMic.onend = () => {
    browserMic = null;
    btn.textContent = '🌐 Brauzer mic';
    btn.classList.remove('active');
  };
  browserMic.start();
}
function musicPlay(){
  const q = document.getElementById('music-input').value.trim();
  if(!q) return;
  api('/api/music/play',{query:q});
  document.getElementById('music-input').value='';
  log('Qidirmoqda: '+q);
}
function musicStop(){ api('/api/music/stop'); }
function ledAll(a){ api('/api/led/all/'+a); }

function buildGrids(state){
  const lg = document.getElementById('led-grid');
  const sg = document.getElementById('servo-grid');
  lg.innerHTML=''; sg.innerHTML='';
  for(const [room,info] of Object.entries(ROOMS)){
    const on = state.leds?.[room]==='on';
    lg.innerHTML += `<div class="led-card ${on?'lit':''}" id="lc-${room}">
      <h3>${info.label}</h3>
      <div class="row">
        <button class="btn btn-green ${on?'active':''}" onclick="api('/api/led/${room}/on')">Yoq</button>
        <button class="btn btn-red   ${!on?'active':''}" onclick="api('/api/led/${room}/off')">O'chir</button>
      </div></div>`;
    if(info.servo){
      const open = state.servos?.[room]==='open';
      sg.innerHTML += `<div class="led-card" id="sc-${room}">
        <h3>${info.label} eshigi</h3>
        <div class="row">
          <button class="btn btn-blue ${open?'active':''}" onclick="api('/api/servo/${room}/open')">Och</button>
          <button class="btn btn-gray ${!open?'active':''}" onclick="api('/api/servo/${room}/close')">Yop</button>
        </div></div>`;
    }
  }
}

function applyState(d){
  // ESP32
  const on = d.esp_online;
  document.getElementById('edot').className='dot'+(on?' on':'');
  document.getElementById('elabel').textContent=on?'ESP32 online':'ESP32 oflayn';
  document.getElementById('temp').textContent=d.temp??'--';
  document.getElementById('hum').textContent=d.hum??'--';

  // Voice status
  const vs = document.getElementById('vstatus');
  const map={idle:'Tayyor',recording:'🔴 Yozilmoqda...',thinking:'⏳ Fikrlanmoqda...',playing:'🎵 Ijro etilmoqda...',error:'❌ Xato'};
  vs.textContent=map[d.status]||d.status;
  vs.className='voice-status '+(d.status==='idle'?'':d.status);

  recording = d.status==='recording';
  document.getElementById('btn-rec').disabled=recording;
  document.getElementById('btn-stop-rec').disabled=!recording;

  // Texts
  if(d.last_stt)  document.getElementById('stt-text').textContent=d.last_stt;
  if(d.last_response) document.getElementById('resp-text').textContent=d.last_response;

  // Music
  const mn = document.getElementById('music-now');
  if(d.music_playing && d.music_query){
    mn.textContent='▶ '+d.music_query;
    mn.className='music-now playing';
  } else {
    mn.textContent='';
    mn.className='music-now';
  }

  buildGrids(d);
}

// WebSocket
function connectWS(){
  const ws = new WebSocket('ws://'+location.host+'/ws');
  ws.onopen  = () => { wsConnected=true; };
  ws.onmessage = e => {
    try{ applyState(JSON.parse(e.data)); }catch(ex){}
  };
  ws.onclose = () => { wsConnected=false; setTimeout(connectWS, 2000); };
  ws.onerror = () => { wsConnected=false; };
}
connectWS();

// Fallback polling — faqat WS uzilganda ishlaydi
let wsConnected = false;
async function pollStatus(){
  if(wsConnected) return;
  try{
    const r = await fetch('/api/status');
    applyState(await r.json());
  }catch(e){}
}
setInterval(pollStatus, 4000);
pollStatus();
</script>
</body>
</html>
"""

# ── Handlers ──────────────────────────────────────────────────────────────────

async def handle_index(req):
    return web.Response(text=_HTML, content_type="text/html")


async def handle_ws(req):
    """WebSocket: real-time holat push."""
    ws = web.WebSocketResponse()
    await ws.prepare(req)
    ss.add_ws(ws)
    try:
        await ws.send_str(json.dumps(_full_state()))
        async for msg in ws:
            if msg.type == WSMsgType.ERROR:
                break
    finally:
        ss.remove_ws(ws)
    return ws


async def handle_status(req):
    return web.json_response(_full_state())


async def handle_voice_start(req):
    if ss.action_queue is None:
        return web.json_response({"ok": False, "error": "Bender ishlamayapti"}, status=503)
    await ss.action_queue.put("go")
    return web.json_response({"ok": True})


async def handle_text_cmd(req):
    """Matn buyrug'ini to'g'ridan STT ni o'tkazib yuboradi."""
    if ss.action_queue is None:
        return web.json_response({"ok": False, "error": "Bender ishlamayapti"}, status=503)
    try:
        body = await req.json()
        text = body.get("text", "").strip()
    except Exception:
        return web.json_response({"ok": False, "error": "JSON xato"}, status=400)
    if not text:
        return web.json_response({"ok": False, "error": "text bo'sh"}, status=400)
    await ss.action_queue.put(f"text:{text}")
    return web.json_response({"ok": True})


async def handle_voice_stop(req):
    ss.stop_recording.set()
    return web.json_response({"ok": True})


async def handle_music_play(req):
    if ss.action_queue is None:
        return web.json_response({"ok": False, "error": "Bender ishlamayapti"}, status=503)
    try:
        body = await req.json()
        query = body.get("query", "").strip()
    except Exception:
        return web.json_response({"ok": False, "error": "JSON xato"}, status=400)
    if not query:
        return web.json_response({"ok": False, "error": "query bo'sh"}, status=400)
    await ss.action_queue.put(f"play:{query}")
    return web.json_response({"ok": True})


async def handle_music_stop(req):
    if ss.action_queue is None:
        return web.json_response({"ok": False, "error": "Bender ishlamayapti"}, status=503)
    await ss.action_queue.put("stop_music")
    return web.json_response({"ok": True})


async def handle_led(req):
    room   = req.match_info["room"]
    action = req.match_info["action"]
    if action not in ("on", "off", "toggle"):
        return web.json_response({"ok": False, "error": "noto'g'ri action"}, status=400)
    sh = get_smart_home()
    sh.led(room, action)
    names = {"pastki": "Pastdagi", "pianina": "Pianina", "shkaf": "Shkaf", "all": "Hamma"}
    return web.json_response({"ok": True, "msg": f"{names.get(room, room)} → {action}"})


async def handle_servo(req):
    room   = req.match_info["room"]
    action = req.match_info["action"]
    if action not in ("open", "close"):
        return web.json_response({"ok": False, "error": "noto'g'ri action"}, status=400)
    sh = get_smart_home()
    sh.servo(room, action)
    acts = {"open": "ochildi", "close": "yopildi"}
    return web.json_response({"ok": True, "msg": f"Eshik {acts.get(action, action)}"})


def _full_state() -> dict:
    """Barcha holat — WebSocket va /api/status uchun."""
    sh = get_smart_home()
    hw = sh.get_state()
    dht = hw.get("dht22", {})
    return {
        **ss.state,
        "esp_online": hw.get("online", False),
        "leds":       hw.get("led", {}),
        "servos":     hw.get("servo", {}),
        "temp":       dht.get("temp"),
        "hum":        dht.get("hum"),
    }


# ── App ───────────────────────────────────────────────────────────────────────

def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/",                           handle_index)
    app.router.add_get("/ws",                         handle_ws)
    app.router.add_get("/api/status",                 handle_status)
    app.router.add_post("/api/voice/start",           handle_voice_start)
    app.router.add_post("/api/voice/stop",            handle_voice_stop)
    app.router.add_post("/api/text",                  handle_text_cmd)
    app.router.add_post("/api/music/play",            handle_music_play)
    app.router.add_post("/api/music/stop",            handle_music_stop)
    app.router.add_post("/api/led/{room}/{action}",   handle_led)
    app.router.add_post("/api/servo/{room}/{action}", handle_servo)
    return app


async def start_web(host: str = "0.0.0.0", port: int = WEB_PORT):
    import socket, logging
    # Access log loglarini o'chirish
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    app = create_app()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        ip = "Pi-IP"
    print(f"[web_ui] http://{ip}:{port}")
    return runner
