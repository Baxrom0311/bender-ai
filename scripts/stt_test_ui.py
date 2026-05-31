#!/usr/bin/env python3
"""STT test UI — browser da button bosib mikrofon test."""
import asyncio, subprocess, tempfile, wave, os, sys, json, numpy as np
from pathlib import Path
from aiohttp import web

sys.path.insert(0, str(Path(__file__).parent.parent))
import logging; logging.disable(logging.CRITICAL)

PORT = 5050

HTML = """<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bender — STT Test</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0f1117;color:#e2e8f0;font-family:'Segoe UI',sans-serif;
     display:flex;flex-direction:column;align-items:center;justify-content:center;
     min-height:100vh;gap:24px;padding:20px}
h1{font-size:22px;color:#6c63ff}
.card{background:#1a1d27;border:1px solid #2a2d3e;border-radius:16px;
      padding:28px;width:100%;max-width:520px;text-align:center}
#btn{background:#6c63ff;color:#fff;border:none;border-radius:12px;
     padding:18px 40px;font-size:18px;cursor:pointer;width:100%;
     transition:.2s;font-weight:600}
#btn:hover{filter:brightness(1.15)}
#btn:disabled{background:#3a3d4e;cursor:not-allowed}
#btn.recording{background:#ef4444;animation:pulse 1s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.7}}
#status{margin-top:16px;font-size:14px;color:#94a3b8;min-height:20px}
#result{margin-top:20px;background:#0f1117;border-radius:10px;padding:16px;
        text-align:left;min-height:60px;display:none}
#result .label{font-size:11px;color:#64748b;text-transform:uppercase;
               letter-spacing:.05em;margin-bottom:6px}
#result .text{font-size:17px;color:#22c55e;font-weight:500;word-break:break-word}
#result .text.empty{color:#ef4444}
.metrics{display:flex;gap:12px;margin-top:12px;flex-wrap:wrap}
.metric{background:#1a1d27;border:1px solid #2a2d3e;border-radius:8px;
        padding:8px 14px;font-size:12px;flex:1;min-width:80px}
.metric .val{font-size:18px;font-weight:700;color:#6c63ff}
.metric .lbl{color:#64748b;font-size:11px}
#history{width:100%;max-width:520px}
#history h3{font-size:13px;color:#64748b;margin-bottom:8px;text-transform:uppercase;
            letter-spacing:.05em}
.hist-item{background:#1a1d27;border:1px solid #2a2d3e;border-radius:8px;
           padding:10px 14px;margin-bottom:6px;font-size:14px}
.hist-item .t{color:#22c55e}
.hist-item .t.empty{color:#ef4444;font-style:italic}
.hist-item .m{color:#64748b;font-size:11px;margin-top:3px}
select{background:#0f1117;border:1px solid #2a2d3e;color:#e2e8f0;
       padding:8px 12px;border-radius:8px;font-size:14px;cursor:pointer}
</style>
</head>
<body>
<h1>🎤 Bender STT Testi</h1>

<div class="card">
  <div style="margin-bottom:16px;display:flex;gap:10px;justify-content:center;align-items:center">
    <label style="font-size:13px;color:#94a3b8">Muddat:</label>
    <select id="dur">
      <option value="4">4 soniya</option>
      <option value="6" selected>6 soniya</option>
      <option value="8">8 soniya</option>
      <option value="10">10 soniya</option>
    </select>
  </div>

  <button id="btn" onclick="record()">🎤 &nbsp; Yozib olish</button>
  <div id="status">Tugmani bosing va gapirishni boshlang</div>

  <div id="result">
    <div class="label">Eshitildi</div>
    <div class="text" id="res-text"></div>
    <div class="metrics" id="metrics"></div>
    <div style="display:flex;gap:8px;margin-top:14px;flex-wrap:wrap">
      <button id="play-btn" onclick="playback()"
        style="background:#1e293b;border:1px solid #6c63ff;color:#6c63ff;
               border-radius:8px;padding:8px 20px;cursor:pointer;font-size:14px;display:none">
        ▶&nbsp; Ovozni eshitish
      </button>
      <button id="gemini-btn" onclick="retryGemini()"
        style="background:#1e293b;border:1px solid #22c55e;color:#22c55e;
               border-radius:8px;padding:8px 20px;cursor:pointer;font-size:14px;display:none">
        🤖&nbsp; Gemini bilan sinab ko'r
      </button>
    </div>
  </div>
</div>

<div id="history" style="display:none">
  <h3>Tarix</h3>
  <div id="hist-list"></div>
</div>

<script>
let history = [];

async function record() {
  const btn = document.getElementById('btn');
  const status = document.getElementById('status');
  const dur = parseInt(document.getElementById('dur').value);

  btn.disabled = true;
  btn.classList.add('recording');
  btn.textContent = '⏺ Yozilmoqda...';
  status.textContent = `Gapirishni boshlang — ${dur} soniya`;

  // Countdown
  for (let i = dur; i > 0; i--) {
    status.textContent = `🎤 Gapiring — ${i} soniya qoldi`;
    await new Promise(r => setTimeout(r, 1000));
  }
  status.textContent = '⚙️ STT ishlamoqda...';
  btn.textContent = '⚙️ Tahlil...';

  try {
    const res = await fetch(`/record?dur=${dur}`);
    const data = await res.json();
    showResult(data);
    addHistory(data);
  } catch(e) {
    status.textContent = '✗ Xato: ' + e.message;
  }

  btn.disabled = false;
  btn.classList.remove('recording');
  btn.textContent = '🎤 \xa0 Yozib olish';
}

function showResult(d) {
  const result = document.getElementById('result');
  const resText = document.getElementById('res-text');
  const metrics = document.getElementById('metrics');

  result.style.display = 'block';

  if (d.text) {
    resText.textContent = d.text;
    resText.className = 'text';
    document.getElementById('status').textContent = '✓ Tayyor!';
  } else {
    resText.textContent = d.rms < 120 ? 'Ovoz juda past — mic ga yaqin gapiring' : 'Nutq aniqlanmadi';
    resText.className = 'text empty';
    document.getElementById('status').textContent = '⚠ Eshitilmadi';
  }
  // Playback tugmasini ko'rsatish
  const playBtn   = document.getElementById('play-btn');
  const geminiBtn = document.getElementById('gemini-btn');
  if (d.has_audio) {
    playBtn.style.display   = 'inline-block';
    geminiBtn.style.display = 'inline-block';
  }

  const rmsOk = d.rms > 500;
  const snrOk = d.snr > 8;
  metrics.innerHTML = `
    <div class="metric">
      <div class="val" style="color:${rmsOk?'#22c55e':'#ef4444'}">${Math.round(d.rms)}</div>
      <div class="lbl">Signal RMS</div>
    </div>
    <div class="metric">
      <div class="val" style="color:${snrOk?'#22c55e':'#eab308'}">${d.snr.toFixed(1)}</div>
      <div class="lbl">SNR dB</div>
    </div>
    <div class="metric">
      <div class="val" style="color:#6c63ff">${Math.round(d.peak)}</div>
      <div class="lbl">Peak</div>
    </div>
    <div class="metric">
      <div class="val" style="color:${d.text?'#22c55e':'#ef4444'}">${d.text ? d.text.split(' ').length+'s' : '0s'}</div>
      <div class="lbl">So'z</div>
    </div>
  `;
}

async function retryGemini() {
  const btn = document.getElementById('gemini-btn');
  btn.disabled = true;
  btn.textContent = '⏳ Gemini...';
  try {
    const res = await fetch('/gemini');
    const d = await res.json();
    const resText = document.getElementById('res-text');
    if (d.text) {
      resText.textContent = '🤖 Gemini: ' + d.text;
      resText.className = 'text';
    } else {
      resText.textContent = '🤖 Gemini: eshitilmadi';
      resText.className = 'text empty';
    }
  } catch(e) {}
  btn.disabled = false;
  btn.textContent = '🤖\xa0 Gemini bilan sinab ko\'r';
}

async function playback() {
  const btn = document.getElementById('play-btn');
  btn.disabled = true;
  btn.textContent = '⏳ Ijro etilmoqda...';
  await fetch('/playback');
  btn.disabled = false;
  btn.textContent = '▶\xa0 Ovozni eshitish';
}

function addHistory(d) {
  history.unshift(d);
  const histDiv = document.getElementById('history');
  const histList = document.getElementById('hist-list');
  histDiv.style.display = 'block';

  histList.innerHTML = history.slice(0,5).map(h => `
    <div class="hist-item">
      <div class="t ${h.text?'':'empty'}">${h.text || '— eshitilmadi'}</div>
      <div class="m">RMS:${Math.round(h.rms)} · SNR:${h.snr.toFixed(1)}dB · Peak:${Math.round(h.peak)}</div>
    </div>
  `).join('');
}
</script>
</body>
</html>"""


async def handle_index(req):
    return web.Response(text=HTML, content_type='text/html')


_last_wav: str = ''   # oxirgi yozilgan fayl (playback uchun)


async def handle_record(req):
    global _last_wav
    dur = int(req.rel_url.query.get('dur', 6))
    dur = max(2, min(15, dur))

    tmp = tempfile.NamedTemporaryFile(suffix='.wav', delete=False, dir='/dev/shm')
    p = tmp.name; tmp.close()

    r = await asyncio.to_thread(
        lambda: subprocess.run(
            ['arecord', '-D', 'plughw:0,0', '-f', 'S16_LE',
             '-r', '16000', '-c', '1', '-d', str(dur), p],
            capture_output=True
        )
    )

    if r.returncode != 0 or not os.path.exists(p):
        return web.json_response({'error': 'record failed', 'text': '', 'rms': 0, 'snr': 0, 'peak': 0})

    with wave.open(p) as wf:
        raw = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32)

    rms  = float(np.sqrt(np.mean(raw ** 2)))
    peak = float(np.max(np.abs(raw)))

    # Background: 0.5s bo'laklardagi MINIMUM RMS (eng jim qism)
    seg = 8000
    seg_rms = [np.sqrt(np.mean(raw[i:i+seg]**2)) for i in range(0, max(1,len(raw)-seg), seg//2)]
    bg = float(min(seg_rms)) if seg_rms else rms
    snr = float(20 * np.log10(rms / (bg + 1)))

    # Eski faylni o'chirib, yangi saqlash
    if _last_wav and os.path.exists(_last_wav):
        os.unlink(_last_wav)
    _last_wav = p

    text = ''
    if rms > 80:  # 150 dan 80 ga — faqat to'liq jimlik o'tkazmaydi
        from alisa.voice.stt import transcribe
        with open(p, 'rb') as f:
            audio_bytes = f.read()
        text = (await asyncio.to_thread(transcribe, audio_bytes)) or ''

    return web.json_response({
        'text': text,
        'rms':  rms,
        'peak': peak,
        'snr':  snr,
        'bg':   bg,
        'has_audio': True,
    })


async def handle_gemini(req):
    """Oxirgi yozilgan ovozni Gemini STT bilan qayta tahlil qilish."""
    global _last_wav
    if not _last_wav or not os.path.exists(_last_wav):
        return web.json_response({'text': '', 'error': 'Fayl yo\'q'})
    from alisa.voice.stt import _transcribe_gemini, _normalize_audio
    from alisa.voice.audio_io import _get_webrtc
    with open(_last_wav, 'rb') as f:
        raw = f.read()
    processed = _normalize_audio(_get_webrtc().process_wav(raw))
    text = await asyncio.to_thread(_transcribe_gemini, processed)
    return web.json_response({'text': text or ''})


async def handle_playback(req):
    """Oxirgi yozilgan ovozni BT speaker dan ijro etish."""
    global _last_wav
    if not _last_wav or not os.path.exists(_last_wav):
        return web.json_response({'ok': False, 'error': 'Fayl yo\'q'})
    await asyncio.to_thread(
        lambda: subprocess.run(
            ['aplay', '-D', 'pulse', _last_wav],
            capture_output=True, timeout=30
        )
    )
    return web.json_response({'ok': True})


async def main():
    app = web.Application()
    app.router.add_get('/', handle_index)
    app.router.add_get('/record', handle_record)
    app.router.add_get('/playback', handle_playback)
    app.router.add_get('/gemini',   handle_gemini)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', PORT)
    await site.start()

    print(f'\n  ✓ STT Test UI ishga tushdi')
    print(f'  Browser da oching: http://localhost:{PORT}')
    print(f'\n  To\'xtatish: Ctrl+C\n')

    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await runner.cleanup()


if __name__ == '__main__':
    asyncio.run(main())
