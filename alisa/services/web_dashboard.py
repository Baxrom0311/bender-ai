"""Bender AI — Web Dashboard (port 8080).

Tablar:
  / → Monitor   — tizim holati, LLM, performance
  /settings     — sozlamalar (config.yaml)
  /sounds       — tasdiq ovozi tanlash
  /training     — wake word model o'qitish
"""

import asyncio
import json
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import structlog
import yaml
from aiohttp import web

from alisa.services.health import get_system_stats, is_system_healthy, get_cpu_temperature
from alisa.brain.llm_manager import get_llm_manager
from alisa.core.config import get_config, reset_config
from alisa.services.performance_monitor import get_performance_monitor
from alisa.voice.audio_io import ALSA_OUTPUT

logger = structlog.get_logger()

PROJECT_ROOT = Path(__file__).parent.parent.parent
CONFIG_PATH  = PROJECT_ROOT / "config.yaml"
SAMPLES_DIR  = PROJECT_ROOT / "wake_models" / "bender_samples"
WAKE_MODELS  = PROJECT_ROOT / "wake_models"


# ─────────────────────────────────────────────────────────────
#  HTML
# ─────────────────────────────────────────────────────────────

_HTML = r"""<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bender AI — Panel</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
:root{--bg:#0f1117;--card:#1a1d27;--border:#2a2d3e;--accent:#6c63ff;
      --green:#22c55e;--yellow:#eab308;--red:#ef4444;--text:#e2e8f0;--muted:#64748b}
body{background:var(--bg);color:var(--text);font-family:'Segoe UI',system-ui,sans-serif;min-height:100vh}
nav{background:var(--card);border-bottom:1px solid var(--border);
    display:flex;align-items:center;padding:0 24px;height:56px;gap:8px;position:sticky;top:0;z-index:100}
nav h1{font-size:16px;font-weight:700;color:var(--accent);margin-right:24px;white-space:nowrap}
nav button{background:none;border:none;color:var(--muted);padding:6px 14px;
           border-radius:6px;cursor:pointer;font-size:14px;transition:.15s}
nav button.active,nav button:hover{background:var(--accent);color:#fff}
main{max-width:1100px;margin:24px auto;padding:0 16px}
.tab{display:none}.tab.active{display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:600px){.grid2{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:20px}
.card h3{font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin-bottom:14px}
.row{display:flex;justify-content:space-between;align-items:center;
     padding:6px 0;border-bottom:1px solid var(--border);font-size:14px}
.row:last-child{border:none}
.badge{padding:2px 8px;border-radius:99px;font-size:12px;font-weight:600}
.ok{background:#166534;color:var(--green)}.warn{background:#713f12;color:var(--yellow)}.err{background:#7f1d1d;color:var(--red)}
.bar-wrap{background:#0f1117;border-radius:4px;height:8px;overflow:hidden;flex:1;margin:0 10px}
.bar{height:100%;border-radius:4px;transition:.4s}
.btn{background:var(--accent);color:#fff;border:none;padding:8px 18px;
     border-radius:8px;cursor:pointer;font-size:14px;font-weight:500;transition:.15s}
.btn:hover{filter:brightness(1.15)}.btn:disabled{opacity:.4;cursor:not-allowed}
.btn-sm{padding:5px 12px;font-size:13px}
.btn-outline{background:none;border:1px solid var(--accent);color:var(--accent)}
.btn-outline:hover{background:var(--accent);color:#fff}
.btn-danger{background:#7f1d1d;color:var(--red);border:1px solid var(--red)}
.btn-danger:hover{background:var(--red);color:#fff}
.input{background:#0f1117;border:1px solid var(--border);color:var(--text);
       padding:8px 12px;border-radius:8px;font-size:14px;width:100%}
.input:focus{outline:none;border-color:var(--accent)}
select.input{cursor:pointer}
label{font-size:13px;color:var(--muted);display:block;margin-bottom:4px;margin-top:12px}
label:first-child{margin-top:0}
.form-row{display:flex;gap:8px;align-items:flex-end}
.form-row .input{flex:1}
.sound-item{display:flex;align-items:center;gap:10px;
            padding:10px;border-radius:8px;border:2px solid var(--border);
            margin-bottom:8px;cursor:pointer;transition:.15s}
.sound-item:hover{border-color:var(--accent)}
.sound-item.selected{border-color:var(--accent);background:#1a1d35}
.sound-name{flex:1;font-size:14px}
.sound-dur{font-size:12px;color:var(--muted)}
.progress-wrap{background:#0f1117;border-radius:8px;height:20px;overflow:hidden;margin:8px 0}
.progress-bar{height:100%;background:var(--accent);border-radius:8px;
              display:flex;align-items:center;justify-content:center;
              font-size:11px;font-weight:700;transition:.5s;color:#fff}
.log-box{background:#0f1117;border:1px solid var(--border);border-radius:8px;
         padding:12px;font-size:12px;font-family:monospace;
         max-height:180px;overflow-y:auto;color:#94a3b8}
.log-box p{margin:2px 0}
.stat-num{font-size:28px;font-weight:700;color:var(--accent)}
.stat-label{font-size:12px;color:var(--muted)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.chip{background:#1e293b;border:1px solid var(--border);border-radius:99px;
      padding:3px 10px;font-size:12px}
.divider{height:1px;background:var(--border);margin:16px 0}
.saved-msg{color:var(--green);font-size:13px;display:none;margin-top:8px}
</style>
</head>
<body>

<nav>
  <h1>🤖 Bender AI</h1>
  <button class="active" onclick="tab('monitor',this)">📊 Monitor</button>
  <button onclick="tab('sounds',this)">🔊 Ovozlar</button>
  <button onclick="tab('settings',this)">⚙️ Sozlamalar</button>
  <button onclick="tab('training',this)">🎯 O'qitish</button>
</nav>

<main>

<!-- ═══════════════════════════════ MONITOR ═══════════════════════════════ -->
<div id="tab-monitor" class="tab active">
  <div class="grid" style="margin-bottom:16px">
    <div class="card">
      <h3>Tizim holati</h3>
      <div id="m-health">Yuklanmoqda...</div>
    </div>
    <div class="card">
      <h3>LLM Provayderlar</h3>
      <div id="m-providers">Yuklanmoqda...</div>
    </div>
    <div class="card">
      <h3>Performance</h3>
      <div id="m-perf">Yuklanmoqda...</div>
    </div>
    <div class="card">
      <h3>Wake Word</h3>
      <div id="m-wakeword">Yuklanmoqda...</div>
    </div>
  </div>
</div>

<!-- ═══════════════════════════════ SOUNDS ════════════════════════════════ -->
<div id="tab-sounds" class="tab">
  <div class="grid2">
    <div class="card">
      <h3>Tasdiq ovozi tanlash</h3>
      <p style="font-size:13px;color:var(--muted);margin-bottom:14px">
        "Bender" deb aytilganda qaysi ovoz chiqishini tanlang
      </p>
      <div id="sound-list">Yuklanmoqda...</div>
      <div style="margin-top:14px">
        <button class="btn btn-sm" onclick="saveSound()">💾 Saqlash</button>
        <span class="saved-msg" id="sound-saved">✓ Saqlandi!</span>
      </div>
    </div>
    <div class="card">
      <h3>Yangi ovoz yuklash</h3>
      <p style="font-size:13px;color:var(--muted);margin-bottom:14px">
        O'z ovoz faylini yuklash (WAV, 16kHz mono)
      </p>
      <input type="file" accept=".wav" id="sound-upload" class="input" style="padding:6px">
      <label>Nom (masalan: ding2)</label>
      <input class="input" id="sound-upload-name" placeholder="ding2">
      <button class="btn btn-sm" style="margin-top:10px" onclick="uploadSound()">📤 Yuklash</button>
      <div class="divider"></div>
      <h3 style="margin-bottom:10px">Ovoz yaratish (tone)</h3>
      <label>Chastota (Hz)</label>
      <input class="input" id="tone-freq" value="880" type="number">
      <label>Davomiylik (ms)</label>
      <input class="input" id="tone-dur" value="180" type="number">
      <label>Nom</label>
      <input class="input" id="tone-name" value="ding_custom">
      <button class="btn btn-sm" style="margin-top:10px" onclick="createTone()">🎵 Yaratish</button>
    </div>
  </div>
</div>

<!-- ═══════════════════════════════ SETTINGS ══════════════════════════════ -->
<div id="tab-settings" class="tab">
  <div class="grid2">
    <div class="card">
      <h3>Ovoz tanish (STT)</h3>
      <label>Model</label>
      <select class="input" id="s-stt-model">
        <option value="tiny">tiny (tez, kam aniq)</option>
        <option value="small">small (yaxshi)</option>
        <option value="medium">medium (eng aniq, sekin)</option>
        <option value="BlueRaccoon/whisper-small-uz">whisper-small-uz (o'zbek uchun)</option>
      </select>
      <label>Til</label>
      <select class="input" id="s-stt-lang">
        <option value="">auto-detect (uz/ru/en)</option>
        <option value="uz">uz (faqat o'zbek)</option>
        <option value="ru">ru (faqat rus)</option>
        <option value="en">en (faqat ingliz)</option>
      </select>
      <label>VAD min jim (ms)</label>
      <input class="input" id="s-vad-silence" type="number" min="200" max="3000">
      <label>No-speech threshold (0–1)</label>
      <input class="input" id="s-no-speech" type="number" step="0.05" min="0" max="1">
    </div>
    <div class="card">
      <h3>Ovoz sintezi (TTS)</h3>
      <label>Engine</label>
      <select class="input" id="s-tts-engine">
        <option value="auto">auto (internet bo'lsa online)</option>
        <option value="espeak">espeak (offline, har doim)</option>
        <option value="online">online (edge-tts)</option>
      </select>
      <label>O'zbek ovozi</label>
      <select class="input" id="s-tts-uz">
        <option value="uz-UZ-MadinaNeural">Madina (ayol)</option>
        <option value="uz-UZ-SardorNeural">Sardor (erkak)</option>
      </select>
      <label>Rus ovozi</label>
      <select class="input" id="s-tts-ru">
        <option value="ru-RU-DmitryNeural">Dmitry (erkak)</option>
        <option value="ru-RU-SvetlanaNeural">Svetlana (ayol)</option>
      </select>
      <label>Ingliz ovozi</label>
      <select class="input" id="s-tts-en">
        <option value="en-US-GuyNeural">Guy (erkak)</option>
        <option value="en-US-JennyNeural">Jenny (ayol)</option>
      </select>
    </div>
    <div class="card">
      <h3>Wake Word</h3>
      <label>Kalit so'z</label>
      <input class="input" id="s-ww-keyword" placeholder="bender">
      <label>Qo'shimcha so'zlar (vergul bilan)</label>
      <input class="input" id="s-ww-keywords" placeholder="bender, vendor, gender">
      <label>Energy threshold</label>
      <input class="input" id="s-ww-energy" type="number">
    </div>
    <div class="card">
      <h3>Tinglash parametrlari</h3>
      <label>Max davomiylik (soniya)</label>
      <input class="input" id="s-listen-max" type="number" min="5" max="30">
      <label>Jim kutish (ms)</label>
      <input class="input" id="s-listen-silence" type="number" min="300" max="3000">
      <label>Boshlash timeout (soniya)</label>
      <input class="input" id="s-listen-timeout" type="number" min="1" max="10">
    </div>
  </div>
  <div style="margin-top:16px;display:flex;gap:10px;align-items:center">
    <button class="btn" onclick="saveSettings()">💾 Sozlamalarni saqlash</button>
    <button class="btn btn-outline" onclick="loadSettings()">🔄 Qayta yuklash</button>
    <span class="saved-msg" id="settings-saved">✓ Saqlandi! Qayta ishga tushiring.</span>
  </div>
</div>

<!-- ═══════════════════════════════ TRAINING ══════════════════════════════ -->
<div id="tab-training" class="tab">
  <div class="grid2">
    <div class="card">
      <h3>🎤 Ovoz yig'ish</h3>
      <div style="text-align:center;padding:10px 0">
        <div class="stat-num" id="t-sample-count">—</div>
        <div class="stat-label">ta yig'ilgan / 150 maqsad</div>
      </div>
      <div class="progress-wrap">
        <div class="progress-bar" id="t-progress" style="width:0%">0%</div>
      </div>
      <p style="font-size:13px;color:var(--muted);margin:10px 0">
        Terminal da ishga tushiring:<br>
        <code style="color:var(--accent)">./collect_bender.sh</code>
      </p>
      <div class="divider"></div>
      <h3 style="margin-bottom:10px">Model holati</h3>
      <div id="t-model-status">Tekshirilmoqda...</div>
    </div>
    <div class="card">
      <h3>🧠 Model o'qitish</h3>
      <p style="font-size:13px;color:var(--muted);margin-bottom:12px">
        150 ta sample yig'ilgandan keyin o'qiting.
        Google Colab (bepul GPU) tavsiya etiladi.
      </p>
      <div id="t-train-status" style="margin-bottom:12px"></div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <button class="btn" onclick="startTraining('colab')">
          ☁️ Google Colab (tavsiya)
        </button>
        <button class="btn btn-outline" onclick="startTraining('local')">
          🖥️ Local Pi 5 da (sekin)
        </button>
        <button class="btn btn-outline" onclick="checkModel()">
          🔍 Model tekshirish
        </button>
      </div>
      <div class="divider"></div>
      <div class="log-box" id="t-log">
        <p style="color:var(--muted)">Log shu yerda ko'rinadi...</p>
      </div>
    </div>
  </div>
  <div class="card" style="margin-top:16px">
    <h3>Optimizatsiya sozlamalari</h3>
    <div class="grid2" style="margin-top:8px">
      <div>
        <label>Wake word metodi (hozirgi)</label>
        <div id="t-ww-method" style="font-size:14px;margin-top:4px"></div>
        <div class="chips" id="t-ww-chips" style="margin-top:8px"></div>
      </div>
      <div>
        <label>Samplelar papkasi</label>
        <div style="font-size:13px;color:var(--muted);margin-top:4px">
          <code>wake_models/bender_samples/</code>
        </div>
        <button class="btn btn-sm btn-danger" style="margin-top:8px"
                onclick="clearSamples()">🗑️ Samplelarni tozalash</button>
      </div>
    </div>
  </div>
</div>

</main>

<script>
// ─── Tab navigation ───────────────────────────────────────────
function tab(name, btn) {
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('nav button').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-'+name).classList.add('active');
  btn.classList.add('active');
  if (name==='monitor') loadMonitor();
  if (name==='sounds') loadSounds();
  if (name==='settings') loadSettings();
  if (name==='training') loadTraining();
}

// ─── API ──────────────────────────────────────────────────────
async function api(path, method='GET', body=null) {
  const opts = {method, headers:{'Content-Type':'application/json'}};
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch('/api'+path, opts);
  return r.json();
}

// ─── Monitor ─────────────────────────────────────────────────
async function loadMonitor() {
  const [h, p, perf, ww] = await Promise.all([
    api('/health'), api('/providers'), api('/performance'), api('/wakeword')
  ]);

  // Health
  const pct = v => `
    <div class="row"><span>${v.label}</span>
    <div style="display:flex;align-items:center;width:60%">
      <div class="bar-wrap"><div class="bar" style="width:${v.val}%;background:${v.val>80?'#ef4444':v.val>60?'#eab308':'#22c55e'}"></div></div>
      <span style="font-size:12px;min-width:36px;text-align:right">${v.val}%</span>
    </div></div>`;
  document.getElementById('m-health').innerHTML =
    `<div class="row"><span>Holat</span><span class="badge ${h.status==='healthy'?'ok':'warn'}">${h.status}</span></div>` +
    pct({label:'CPU',val:h.cpu_percent}) + pct({label:'RAM',val:h.memory_percent}) +
    pct({label:'Disk',val:h.disk_percent}) +
    (h.temperature?`<div class="row"><span>Harorat</span><span class="badge ${h.temperature>75?'err':h.temperature>60?'warn':'ok'}">${h.temperature}°C</span></div>`:'') +
    `<div class="row"><span>Uptime</span><span style="font-size:12px">${h.uptime}</span></div>`;

  // Providers
  let ph = '';
  for (const [n,i] of Object.entries(p.providers||{})) {
    const ok = i.status==='available';
    ph += `<div class="row"><span>${n}</span>
      <div><span class="badge ${ok?'ok':'err'}">${i.status}</span>
      <span style="font-size:11px;color:var(--muted);margin-left:6px">${i.model||''}</span></div></div>`;
  }
  ph += `<div class="row"><span>Faol</span><span style="color:var(--accent)">${p.last_successful||'—'}</span></div>`;
  document.getElementById('m-providers').innerHTML = ph;

  // Performance
  let perfh = '';
  const ops = perf.summary?.operations||{};
  for (const [name,s] of Object.entries(ops).slice(0,6)) {
    const ms = (s.avg_duration_ms||0).toFixed(0);
    const color = ms>5000?'var(--red)':ms>2000?'var(--yellow)':'var(--green)';
    perfh += `<div class="row"><span style="font-size:13px">${name}</span>
      <span style="color:${color};font-size:13px">${ms}ms</span></div>`;
  }
  document.getElementById('m-perf').innerHTML = perfh || '<div style="color:var(--muted);font-size:13px">Ma\'lumot yo\'q</div>';

  // Wake word
  const wm = ww.method||'energy_stt';
  const wc = wm==='porcupine'?'ok':wm==='oww_custom'?'ok':'warn';
  const desc = {porcupine:'Porcupine — <0.3s ✓', oww_custom:'OpenWakeWord custom ✓', energy_stt:'Energy+STT — sekin ⚠'};
  document.getElementById('m-wakeword').innerHTML =
    `<div class="row"><span>Metod</span><span class="badge ${wc}">${wm}</span></div>` +
    `<div class="row"><span></span><span style="font-size:12px;color:var(--muted)">${desc[wm]||wm}</span></div>` +
    `<div class="row"><span>Kalit so'z</span><span style="color:var(--accent)">${ww.keyword||'—'}</span></div>` +
    `<div class="row"><span>Tasdiq ovozi</span><span style="font-size:12px">${ww.confirmation_sound||'ding.wav'}</span></div>`;
}

// ─── Sounds ───────────────────────────────────────────────────
let selectedSound = '';

async function loadSounds() {
  const data = await api('/sounds');
  selectedSound = data.current || 'ding.wav';
  let html = '';
  for (const s of data.sounds||[]) {
    const sel = s.name===selectedSound ? 'selected' : '';
    html += `<div class="sound-item ${sel}" onclick="selectSound('${s.name}',this)">
      <span style="font-size:20px">${s.name.includes('ding')?'🔔':s.name.includes('ha')?'💬':'🔊'}</span>
      <div>
        <div class="sound-name">${s.name}</div>
        <div class="sound-dur">${s.duration_ms}ms · ${s.size_kb}KB</div>
      </div>
      <button class="btn btn-sm btn-outline" onclick="event.stopPropagation();previewSound('${s.name}')">▶</button>
    </div>`;
  }
  document.getElementById('sound-list').innerHTML = html;
}

function selectSound(name, el) {
  document.querySelectorAll('.sound-item').forEach(i=>i.classList.remove('selected'));
  el.classList.add('selected');
  selectedSound = name;
}

async function previewSound(name) {
  await api('/sounds/preview', 'POST', {name});
}

async function saveSound() {
  await api('/sounds/select', 'POST', {name: selectedSound});
  const m = document.getElementById('sound-saved');
  m.style.display='inline'; setTimeout(()=>m.style.display='none', 3000);
}

async function uploadSound() {
  const file = document.getElementById('sound-upload').files[0];
  const name = document.getElementById('sound-upload-name').value.trim();
  if (!file || !name) return alert('Fayl va nom kiriting');
  const fd = new FormData(); fd.append('file', file); fd.append('name', name);
  await fetch('/api/sounds/upload', {method:'POST', body:fd});
  loadSounds();
}

async function createTone() {
  const freq = parseInt(document.getElementById('tone-freq').value);
  const dur  = parseInt(document.getElementById('tone-dur').value);
  const name = document.getElementById('tone-name').value.trim();
  if (!name) return;
  await api('/sounds/create', 'POST', {freq, duration_ms: dur, name});
  loadSounds();
}

// ─── Settings ─────────────────────────────────────────────────
async function loadSettings() {
  const d = await api('/config/full');
  const stt = d.stt||{}; const tts = d.tts||{}; const ww = d.wake_word||{};
  document.getElementById('s-stt-model').value = stt.model||'tiny';
  document.getElementById('s-stt-lang').value  = stt.language||'';
  document.getElementById('s-vad-silence').value = stt.vad_min_silence_ms||500;
  document.getElementById('s-no-speech').value   = stt.no_speech_threshold||0.6;
  document.getElementById('s-tts-engine').value  = tts.engine||'auto';
  document.getElementById('s-tts-uz').value      = tts.voice||'uz-UZ-MadinaNeural';
  document.getElementById('s-tts-ru').value      = tts.voice_ru||'ru-RU-DmitryNeural';
  document.getElementById('s-tts-en').value      = tts.voice_en||'en-US-GuyNeural';
  document.getElementById('s-ww-keyword').value  = ww.keyword||'bender';
  document.getElementById('s-ww-keywords').value = (ww.keywords||[]).join(', ');
  document.getElementById('s-ww-energy').value   = (ww.energy_gated||{}).threshold||650;
  // listen params stored in assistant config
  const a = d.assistant||{};
  document.getElementById('s-listen-max').value     = a.listen_max_sec||15;
  document.getElementById('s-listen-silence').value = a.listen_silence_ms||1200;
  document.getElementById('s-listen-timeout').value = a.listen_start_timeout||4;
}

async function saveSettings() {
  const keywords = document.getElementById('s-ww-keywords').value
    .split(',').map(s=>s.trim()).filter(Boolean);
  const payload = {
    stt: {
      model: document.getElementById('s-stt-model').value,
      language: document.getElementById('s-stt-lang').value || null,
      vad_min_silence_ms: parseInt(document.getElementById('s-vad-silence').value),
      no_speech_threshold: parseFloat(document.getElementById('s-no-speech').value),
    },
    tts: {
      engine: document.getElementById('s-tts-engine').value,
      voice:    document.getElementById('s-tts-uz').value,
      voice_ru: document.getElementById('s-tts-ru').value,
      voice_en: document.getElementById('s-tts-en').value,
    },
    wake_word: {
      keyword:  document.getElementById('s-ww-keyword').value.trim(),
      keywords: keywords,
      energy_gated: {threshold: parseInt(document.getElementById('s-ww-energy').value)},
    },
    assistant: {
      listen_max_sec:      parseFloat(document.getElementById('s-listen-max').value),
      listen_silence_ms:   parseInt(document.getElementById('s-listen-silence').value),
      listen_start_timeout:parseFloat(document.getElementById('s-listen-timeout').value),
    }
  };
  await api('/config/save', 'POST', payload);
  const m = document.getElementById('settings-saved');
  m.style.display='inline'; setTimeout(()=>m.style.display='none', 4000);
}

// ─── Training ─────────────────────────────────────────────────
let trainLog = [];

async function loadTraining() {
  const d = await api('/training/status');
  const count = d.sample_count||0;
  const target = 150;
  const pct = Math.min(100, Math.round(count/target*100));
  document.getElementById('t-sample-count').textContent = count;
  document.getElementById('t-progress').style.width = pct+'%';
  document.getElementById('t-progress').textContent = pct+'%';

  // Model status
  const ms = d.model_exists ?
    `<div class="badge ok" style="display:inline-block">✓ ${d.model_path}</div>` :
    `<div class="badge err" style="display:inline-block">Model yo'q (o'qiting)</div>`;
  document.getElementById('t-model-status').innerHTML = ms;

  // WW method
  const m = d.ww_method||'energy_stt';
  const mc = m==='porcupine'?'ok':m==='oww_custom'?'ok':'warn';
  document.getElementById('t-ww-method').innerHTML =
    `<span class="badge ${mc}">${m}</span>`;
  const chips = {energy_stt:'Sekin (hozir)', oww_custom:'Tez ✓', porcupine:'Eng tez ✓'};
  document.getElementById('t-ww-chips').innerHTML =
    Object.entries(chips).map(([k,v])=>
      `<span class="chip" style="${k===m?'border-color:var(--accent);color:var(--accent)':''}">${v}</span>`
    ).join('');
}

function addLog(msg) {
  const box = document.getElementById('t-log');
  const p = document.createElement('p');
  p.innerHTML = `<span style="color:var(--muted)">${new Date().toLocaleTimeString()}</span> ${msg}`;
  box.appendChild(p);
  box.scrollTop = box.scrollHeight;
}

async function startTraining(mode) {
  addLog(`O'qitish boshlandi (${mode})...`);
  document.getElementById('t-train-status').innerHTML =
    '<span class="badge warn">Ishlayapti...</span>';
  const d = await api('/training/start', 'POST', {mode});
  if (d.colab_url) {
    addLog(`Colab: <a href="${d.colab_url}" target="_blank" style="color:var(--accent)">${d.colab_url}</a>`);
    addLog(`ZIP fayl: ${d.zip_path}`);
    document.getElementById('t-train-status').innerHTML =
      `<span class="badge ok">Colab tayyor</span>`;
  } else if (d.status === 'started') {
    addLog('Local o\'qitish boshlandi (30-60 daqiqa)...');
  } else if (d.error) {
    addLog(`Xato: ${d.error}`);
    document.getElementById('t-train-status').innerHTML =
      `<span class="badge err">Xato</span>`;
  }
}

async function checkModel() {
  const d = await api('/training/check');
  addLog(d.message);
  loadTraining();
}

async function clearSamples() {
  if (!confirm('Barcha samplelarni o\'chirish? Bu qaytarib bo\'lmaydi.')) return;
  await api('/training/clear_samples', 'POST');
  addLog('Samplelar tozalandi.');
  loadTraining();
}

// ─── Auto-refresh ─────────────────────────────────────────────
loadMonitor();
setInterval(() => {
  const active = document.querySelector('.tab.active');
  if (active?.id === 'tab-monitor') loadMonitor();
  if (active?.id === 'tab-training') loadTraining();
}, 10000);
</script>
</body>
</html>"""


# ─────────────────────────────────────────────────────────────
#  Dashboard class
# ─────────────────────────────────────────────────────────────

class BenderWebDashboard:
    def __init__(self, port: int = 8080):
        self.port = port
        self.app = web.Application()
        self.llm_manager = get_llm_manager()
        self._setup_routes()

    def _setup_routes(self):
        r = self.app.router
        r.add_get('/',                    self._html)
        # Monitor
        r.add_get('/api/health',          self._health)
        r.add_get('/api/providers',       self._providers)
        r.add_get('/api/performance',     self._performance)
        r.add_get('/api/wakeword',        self._wakeword_status)
        # Sounds
        r.add_get('/api/sounds',          self._sounds_list)
        r.add_post('/api/sounds/preview', self._sounds_preview)
        r.add_post('/api/sounds/select',  self._sounds_select)
        r.add_post('/api/sounds/upload',  self._sounds_upload)
        r.add_post('/api/sounds/create',  self._sounds_create)
        r.add_get('/api/sounds/{name}',   self._sounds_serve)
        # Settings
        r.add_get('/api/config/full',     self._config_full)
        r.add_post('/api/config/save',    self._config_save)
        # Training
        r.add_get('/api/training/status', self._training_status)
        r.add_post('/api/training/start', self._training_start)
        r.add_post('/api/training/check', self._training_check)
        r.add_get('/api/training/check',  self._training_check)
        r.add_post('/api/training/clear_samples', self._training_clear)

    # ── HTML ─────────────────────────────────────────────────
    async def _html(self, req):
        return web.Response(text=_HTML, content_type='text/html')

    # ── Monitor ──────────────────────────────────────────────
    async def _health(self, req):
        try:
            s = get_system_stats()
            data = {
                "status": "healthy" if is_system_healthy() else "warning",
                "cpu_percent": s["cpu_percent"],
                "memory_percent": s["memory_percent"],
                "disk_percent": s["disk_percent"],
                "uptime": f"{s['uptime_hours']:.1f} soat",
            }
            try:
                t = get_cpu_temperature()
                if t > 0: data["temperature"] = t
            except Exception:
                pass
            return web.json_response(data)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _providers(self, req):
        try:
            data = {"providers": {}, "last_successful": self.llm_manager.last_successful_provider}
            for p in self.llm_manager.providers:
                stats = self.llm_manager.provider_stats.get(p.name, {})
                data["providers"][p.name] = {
                    "status": "available",
                    "model": getattr(p, 'model', ''),
                    "requests": stats.get("requests", 0),
                    "success_rate": f"{(stats.get('successes',0)/max(stats.get('requests',1),1)*100):.0f}%",
                    "avg_ms": f"{stats.get('avg_response_time',0)*1000:.0f}",
                    "last_error": stats.get("last_error"),
                }
            return web.json_response(data)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _performance(self, req):
        try:
            pm = get_performance_monitor()
            minutes = int(req.query.get('minutes', 60))
            summary = await pm.get_summary(last_minutes=minutes)
            slow = await pm.get_slow_operations(threshold_ms=3000)
            return web.json_response({
                "summary": summary,
                "slow_operations": [
                    {"name": o.name, "duration_ms": o.duration_ms,
                     "timestamp": o.timestamp, "success": o.success}
                    for o in slow[-10:]
                ]
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _wakeword_status(self, req):
        try:
            from alisa.voice.wake_word import WakeWordDetector
            cfg = get_config()
            d = WakeWordDetector()
            sound = cfg.get("assistant", {}).get("confirmation_sound", "ding.wav")
            return web.json_response({
                "method": d._method,
                "keyword": d.keyword,
                "keywords": d.keywords,
                "confirmation_sound": sound,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    # ── Sounds ───────────────────────────────────────────────
    def _get_sounds(self):
        sounds = []
        for f in sorted(PROJECT_ROOT.glob("*.wav")):
            try:
                import wave as wv
                with wv.open(str(f)) as w:
                    dur = round(w.getnframes() / w.getframerate() * 1000)
                sounds.append({
                    "name": f.name,
                    "path": str(f),
                    "duration_ms": dur,
                    "size_kb": round(f.stat().st_size / 1024, 1),
                })
            except Exception:
                pass
        return sounds

    async def _sounds_list(self, req):
        cfg = get_config()
        current = cfg.get("assistant", {}).get("confirmation_sound", "ding.wav")
        return web.json_response({"sounds": self._get_sounds(), "current": current})

    async def _sounds_serve(self, req):
        name = req.match_info['name']
        path = PROJECT_ROOT / name
        if not path.exists() or path.suffix != '.wav':
            return web.Response(status=404)
        return web.FileResponse(path, headers={"Content-Type": "audio/wav"})

    async def _sounds_preview(self, req):
        try:
            data = await req.json()
            path = PROJECT_ROOT / data["name"]
            if path.exists():
                await asyncio.to_thread(
                    lambda: subprocess.run(
                        ["aplay", "-D", ALSA_OUTPUT, str(path)],
                        capture_output=True, timeout=5
                    )
                )
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _sounds_select(self, req):
        try:
            data = await req.json()
            name = data["name"]
            self._config_patch({"assistant": {"confirmation_sound": name}})
            return web.json_response({"ok": True, "selected": name})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _sounds_upload(self, req):
        try:
            reader = await req.multipart()
            name = None
            while True:
                field = await reader.next()
                if field is None:
                    break
                if field.name == 'name':
                    name = (await field.read()).decode()
                elif field.name == 'file':
                    data = await field.read()
                    if name:
                        dest = PROJECT_ROOT / f"{name}.wav"
                        dest.write_bytes(data)
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _sounds_create(self, req):
        try:
            import numpy as np, wave
            data = await req.json()
            freq = int(data.get("freq", 880))
            dur = int(data.get("duration_ms", 200)) / 1000
            name = data.get("name", "custom_tone")
            sr = 16000
            n = int(sr * dur)
            t = __import__('numpy').linspace(0, dur, n, endpoint=False)
            sig = 0.7 * __import__('numpy').sin(2*3.14159*freq*t)
            fade = int(sr * 0.02)
            sig[:fade] *= __import__('numpy').linspace(0, 1, fade)
            sig[-fade:] *= __import__('numpy').linspace(1, 0, fade)
            sig = (sig * 28000).astype(__import__('numpy').int16)
            path = PROJECT_ROOT / f"{name}.wav"
            with wave.open(str(path), 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
                w.writeframes(sig.tobytes())
            return web.json_response({"ok": True, "path": str(path)})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    # ── Settings ─────────────────────────────────────────────
    async def _config_full(self, req):
        try:
            cfg = get_config()
            # API keylarni yashirish
            safe = {
                "stt": cfg.get("stt", {}),
                "tts": cfg.get("tts", {}),
                "wake_word": cfg.get("wake_word", {}),
                "assistant": cfg.get("assistant", {}),
                "language": cfg.get("language", "uz"),
            }
            return web.json_response(safe)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _config_save(self, req):
        try:
            updates = await req.json()
            self._config_patch(updates)
            reset_config()
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    def _config_patch(self, updates: dict):
        """config.yaml ga qisman yangilanishlar qo'shish."""
        if CONFIG_PATH.exists():
            with open(CONFIG_PATH) as f:
                current = yaml.safe_load(f) or {}
        else:
            current = {}

        def deep_merge(base, new):
            for k, v in new.items():
                if isinstance(v, dict) and isinstance(base.get(k), dict):
                    deep_merge(base[k], v)
                else:
                    base[k] = v

        deep_merge(current, updates)
        with open(CONFIG_PATH, 'w') as f:
            yaml.dump(current, f, allow_unicode=True, default_flow_style=False)

    # ── Training ─────────────────────────────────────────────
    async def _training_status(self, req):
        try:
            SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
            count = len(list(SAMPLES_DIR.glob("*.wav")))
            model_path = WAKE_MODELS / "bender.onnx"
            from alisa.voice.wake_word import WakeWordDetector
            d = WakeWordDetector()
            return web.json_response({
                "sample_count": count,
                "model_exists": model_path.exists(),
                "model_path": str(model_path) if model_path.exists() else None,
                "ww_method": d._method,
            })
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _training_start(self, req):
        try:
            data = await req.json()
            mode = data.get("mode", "colab")
            count = len(list(SAMPLES_DIR.glob("*.wav")))
            if count < 50:
                return web.json_response({
                    "error": f"Kamida 50 sample kerak. Hozir: {count}. collect_bender.sh ishga tushiring."
                })
            if mode == "colab":
                # ZIP yaratish
                zip_path = "/tmp/bender_samples.zip"
                subprocess.run(
                    ["zip", "-r", zip_path, str(SAMPLES_DIR)],
                    capture_output=True, timeout=30
                )
                return web.json_response({
                    "status": "ready",
                    "zip_path": zip_path,
                    "sample_count": count,
                    "colab_url": "https://colab.research.google.com/github/dscripka/openWakeWord/blob/main/notebooks/automatic_model_training.ipynb",
                })
            else:
                # Background da local o'qitish
                asyncio.create_task(self._run_local_training())
                return web.json_response({"status": "started"})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _run_local_training(self):
        try:
            proc = await asyncio.create_subprocess_exec(
                "bash", str(PROJECT_ROOT / "train_bender.sh"),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT
            )
            await proc.communicate()
        except Exception as e:
            logger.error("local_training_failed", error=str(e))

    async def _training_check(self, req):
        model = WAKE_MODELS / "bender.onnx"
        if not model.exists():
            return web.json_response({"ok": False, "message": "bender.onnx topilmadi"})
        try:
            from openwakeword.model import Model
            import numpy as np
            m = Model(wakeword_model_paths=[str(model)])
            key = list(m.predict(np.zeros(512, dtype=np.int16)).keys())[0]
            return web.json_response({"ok": True, "message": f"Model OK: {key}"})
        except Exception as e:
            return web.json_response({"ok": False, "message": str(e)})

    async def _training_clear(self, req):
        try:
            import shutil
            if SAMPLES_DIR.exists():
                shutil.rmtree(SAMPLES_DIR)
            SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    # ── Server ───────────────────────────────────────────────
    async def start(self):
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, '0.0.0.0', self.port)
        await site.start()
        logger.info("web_dashboard_started", port=self.port, url=f"http://0.0.0.0:{self.port}")
        return runner

    async def stop(self, runner):
        await runner.cleanup()


_dashboard = None


def get_web_dashboard(port: int = 8080) -> BenderWebDashboard:
    global _dashboard
    if _dashboard is None:
        _dashboard = BenderWebDashboard(port=port)
    return _dashboard


async def main():
    d = get_web_dashboard()
    runner = await d.start()
    print(f"http://localhost:8080  (tarmoqda: http://$(hostname -I | awk '{{print $1}}'):8080)")
    try:
        while True:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        await d.stop(runner)

if __name__ == "__main__":
    asyncio.run(main())
