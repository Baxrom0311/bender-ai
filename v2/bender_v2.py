"""
Bender AI v2 — Cloud-only, button-triggered, streaming TTS

Latency map vs v1:
  Wake word detection   → REMOVED  (button trigger, 0ms)
  SVM warmup dead zone  → REMOVED  (saves 1.5s between interactions)
  Ollama fallback       → REMOVED  (cloud-only, no wait)
  Local Whisper         → REMOVED  (cloud-only)
  TTS file generation   → STREAMING (saves ~600ms: play starts on first MP3 chunk)

Pipeline:
  [Space/Enter] → arecord (VAD) → Gemini STT → Gemini LLM stream
                → sentence splitter → edge-tts stream → ffmpeg → aplay

Config: reads from ../config.yaml (same file as v1)
Run:    ../.venv/bin/python v2/bender_v2.py
"""

import asyncio
import base64
import io
import json
import os
import re
import select
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone, timedelta
import wave
from pathlib import Path

import httpx
import numpy as np
import structlog
import yaml

# Smart Home (ixtiyoriy — ESP32 ulangan bo'lsa ishlaydi)
try:
    _sh_dir = str(Path(__file__).parent)
    if _sh_dir not in __import__('sys').path:
        __import__('sys').path.insert(0, _sh_dir)
    from smart_home import get_smart_home, parse_smart_home_cmd, execute_smart_cmd
    _SMART_HOME = get_smart_home()
except Exception as _sh_err:
    print(f"[smart_home] yuklanmadi: {_sh_err}")
    _SMART_HOME = None

    def parse_smart_home_cmd(text): return None
    def execute_smart_cmd(cmd): return "Smart home ulangan emas."

# Display (ixtiyoriy — ulanmasa ishlayveradi)
try:
    _v2_dir = str(Path(__file__).parent)
    if _v2_dir not in __import__('sys').path:
        __import__('sys').path.insert(0, _v2_dir)
    from display import OLEDDisplay
    _DISPLAY: OLEDDisplay | None = OLEDDisplay()
    if not _DISPLAY._ok:
        _DISPLAY = None
except Exception as _disp_err:
    print(f"[display] yuklanmadi: {_disp_err}")
    _DISPLAY = None

# Shared state (web UI bilan umumiy)
try:
    import shared_state as _ss
except ImportError:
    _ss = None

# GPIO knopka (ixtiyoriy — GPIO17, pull-up, press=LOW)
BUTTON_GPIO_PIN = 17   # physical pin 11 → GND (pin 9)
_BUTTON = None
try:
    if "/usr/lib/python3/dist-packages" not in sys.path:
        sys.path.insert(0, "/usr/lib/python3/dist-packages")
    from gpiozero import Button as _GpioButton
    _BUTTON = _GpioButton(BUTTON_GPIO_PIN, pull_up=True, bounce_time=0.05)
    print(f"[button] GPIO {BUTTON_GPIO_PIN} tayyor (bosib turing = yozish)")
except Exception as _btn_err:
    print(f"[button] GPIO yuklanmadi: {_btn_err} → klaviatura rejimi")

ROOT    = Path(__file__).parent.parent
_YTDLP  = str(ROOT / ".venv" / "bin" / "yt-dlp")

# ── Logging: terminal + fayl ──────────────────────────────────────────────────

import logging

_LOG_DIR  = ROOT / "logs"
_LOG_DIR.mkdir(exist_ok=True)
_LOG_FILE = _LOG_DIR / "bender_v2.log"

_root_log = logging.getLogger()
_root_log.setLevel(logging.INFO)

# httpx va huma debug loglarini o'chirish
for _noisy in ("httpx", "httpcore", "hpack", "urllib3"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# Console handler (rangli, structlog default)
_sh = logging.StreamHandler(sys.stderr)
_sh.setFormatter(logging.Formatter("%(message)s"))
_root_log.addHandler(_sh)

# Fayl handler — append rejim, UTF-8
_fh = logging.FileHandler(_LOG_FILE, mode="a", encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
_root_log.addHandler(_fh)

# structlog → Python logging orqali
structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="%H:%M:%S"),
        structlog.dev.ConsoleRenderer(),
    ],
    wrapper_class=structlog.stdlib.BoundLogger,
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    cache_logger_on_first_use=True,
)

# ── Config ────────────────────────────────────────────────────────────────────

def _load_config() -> dict:
    cfg_path = ROOT / "config.yaml"
    with open(cfg_path) as f:
        return yaml.safe_load(f)

CFG = _load_config()

_gemini_key  = next(
    (p["api_key"] for p in CFG.get("llm", {}).get("providers", []) if p.get("name") == "gemini"),
    ""
)
_gemini_model = next(
    (p.get("model", "gemini-2.5-flash") for p in CFG.get("llm", {}).get("providers", []) if p.get("name") == "gemini"),
    "gemini-2.5-flash"
)
def _detect_usb_capture() -> str:
    """USB capture card nomini avtomatik topish (card raqami o'zgarsa ham ishlaydi)."""
    try:
        r = subprocess.run(["arecord", "-l"], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if "card" in line.lower():
                import re as _re2
                m = _re2.search(r"card (\d+):.*?\[(.*?)\]", line)
                if m:
                    return f"plughw:{m.group(2).strip().replace(' ','')},0"
    except Exception:
        pass
    return "plughw:0,0"

_ALSA_INPUT  = CFG.get("audio", {}).get("input_device_name", "") or _detect_usb_capture()
_ALSA_OUTPUT = CFG.get("audio", {}).get("output_device_name", "") or "pulse"
_SAMPLE_RATE = CFG.get("audio", {}).get("sample_rate", 16000)

_TTS_VOICES  = {
    "uz": (CFG.get("tts", {}).get("voice", "uz-UZ-SardorNeural"),
           CFG.get("tts", {}).get("pitch", "-20Hz"),
           CFG.get("tts", {}).get("rate",  "+5%")),
    "ru": (CFG.get("tts", {}).get("voice_ru", "ru-RU-DmitryNeural"), "+0Hz", "+0%"),
    "en": (CFG.get("tts", {}).get("voice_en", "en-US-GuyNeural"),    "+0Hz", "+0%"),
}

_SYSTEM_PROMPT = (
    "You are Bender, a voice assistant. Strict rules:\n"
    "1. Respond ONLY in the same language as the user's message. Never mix languages.\n"
    "2. Maximum 2 short sentences. No lists, no headers.\n"
    "3. If the input is unclear or garbled, ask to repeat — in the SAME language "
    "(e.g. 'Повторите, пожалуйста.' or 'Qaytadan ayting.' or 'Please repeat.').\n"
    "4. Never respond in Uzbek if the question is in Russian or English."
)

logger = structlog.get_logger()

# ── Offline mode ──────────────────────────────────────────────────────────────

_OFFLINE_MODE = False

_OFFLINE_ON_RE = re.compile(
    r"offline\s*mode|oflayn\s*rejim|offline\s*rejim|oflayn\s*mod\b"
    r"|offline\s*ga\s*o[''`]t|oflayn\s*ga\s*o[''`]t|oflaynga\s*o[''`]t"
    r"|offline\s*qil|internetsiz\s*rejim"
    r"|офлайн\s*режим|переключись?\s*в\s*офлайн|выключи\s*интернет"
    r"|go\s*offline|switch\s*to\s*offline|offline\s*mode\s*on",
    re.I,
)
_OFFLINE_OFF_RE = re.compile(
    r"online\s*mode|onlayn\s*rejim|online\s*rejim|onlayn\s*mod\b"
    r"|online\s*ga\s*o[''`]t|onlayn\s*ga\s*o[''`]t|onlaynга\s*o[''`]t"
    r"|online\s*qil|internetli\s*rejim"
    r"|онлайн\s*режим|переключись?\s*в\s*онлайн|включи\s*интернет"
    r"|go\s*online|switch\s*to\s*online|online\s*mode\s*on",
    re.I,
)

_OFFLINE_REPLIES = {
    "on": {
        "uz": "Oflayn rejimga o'tdim. Faqat uy boshqaruvini qila olaman.",
        "ru": "Перехожу в офлайн режим. Буду управлять только умным домом.",
        "en": "Switching to offline mode. I can only control smart home devices.",
    },
    "off": {
        "uz": "Onlayn rejimga qaytdim. Hamma funksiyalar ishlaydi.",
        "ru": "Возвращаюсь в онлайн режим. Все функции работают.",
        "en": "Back to online mode. All features are available.",
    },
    "blocked_music": {
        "uz": "Oflayn rejimda musiqa qo'ya olmayman.",
        "ru": "В офлайн режиме музыка недоступна.",
        "en": "Music is not available in offline mode.",
    },
    "blocked_llm": {
        "uz": "Oflayn rejimda internet savollariga javob bera olmayman. Faqat uy boshqaruvini qila olaman.",
        "ru": "В офлайн режиме не могу отвечать на вопросы. Только управление домом.",
        "en": "In offline mode I cannot answer questions. Smart home only.",
    },
}


def _set_offline(offline: bool):
    global _OFFLINE_MODE
    _OFFLINE_MODE = offline
    if _DISPLAY:
        _DISPLAY.set_offline(offline)


def _disp_state(st: str):
    if _DISPLAY:
        _DISPLAY.set_state(st)
    if _ss and _ss.action_queue is not None:
        asyncio.get_event_loop().create_task(
            _ss.broadcast({"status": st})
        )


def _disp_stt(text: str):
    if _DISPLAY:
        _DISPLAY.set_stt(text)
    if _ss and _ss.action_queue is not None:
        asyncio.get_event_loop().create_task(
            _ss.broadcast({"last_stt": text})
        )

# ── Language detection ────────────────────────────────────────────────────────

_CYR = re.compile(r'[а-яёА-ЯЁ]')
_LAT = re.compile(r'[a-zA-Z]')
_UZB = re.compile(
    r"\b(nima|qanday|nech|men|sen|bu|va|ham|uchun|bilan|kerak|bor|qil|ayt"
    r"|salom|rahmat|yaxshi|qani|nega|qayer|qachon|hozir|bugun|ertaga|kecha"
    r"|haqida|haqinda|aytib|ber|bersin|qiling|qil|ko'r|ko'ring"
    r"|o'zbek|o'zbekiston|assalomu|xayr|nega|lekin|yoki|agar"
    r"|yaxshimi|kerakmi|bormi|yo'qmi|qilaman|qilamiz)\b", re.I
)
_ENG = re.compile(
    r"\b(the|is|are|was|were|it|this|that|what|how|why|when|where|who"
    r"|i'm|you're|he's|she's|we're|they're|i|you|he|she|we|they"
    r"|and|or|but|for|with|about|from|have|has|had"
    r"|will|would|can|could|should|may|might"
    r"|good|bad|yes|no|tell|say|please|thank|hello|hi|okay|ok"
    r"|describe|explain|compare|which|best|better|worse)\b", re.I
)


def _detect_lang(text: str) -> str:
    """Til aniqlash: ru / en / uz."""
    cyr = len(_CYR.findall(text))
    lat = len(_LAT.findall(text))

    # Asosan kirillcha → rus
    if cyr > max(lat * 0.5, 2):
        return "ru"

    uzb_hits = len(_UZB.findall(text))
    eng_hits = len(_ENG.findall(text))

    if uzb_hits >= 1 and uzb_hits >= eng_hits:
        return "uz"
    if eng_hits >= 2:
        return "en"
    # Default: o'zbek assistent bo'lgani uchun
    return "uz"


# ── STT — Gemini API ──────────────────────────────────────────────────────────

# STT uchun prompt matnini qaytarib yuborilganda filtrlaymiz
_STT_PROMPT_MARKERS = (
    "audio yozuvdagi", "matn shaklida yozing", "transcribe",
    "faqat gaplarni", "hech qanday izoh", "bo'sh matn qoldiring",
)
_STT_GARBAGE = {
    "thank you", "bye", "bye bye", "you", "the", "a",
    "[blank_audio]", "[silence]", "[music]", "...", ". . .",
    "э", "эм", "ну", "м", "мм", "хм", "uh", "um", "ah", "hmm",
    "nutq", "nutq yo'q", "audio", "bo'sh",
}
_STT_GARBAGE_PHRASES = (
    "thank you for watching", "thank you for listening",
    "thanks for watching", "like and subscribe",
    "audio faylda nutq", "audio da nutq yo'q",
)


def _clean_stt(text: str) -> str:
    if not text:
        return ""
    t = text.strip()
    tl = t.lower().strip(".,!?;: ")
    if not tl or len(tl) < 2:
        return ""
    if tl in _STT_GARBAGE:
        return ""
    if any(tl.startswith(p) for p in _STT_GARBAGE_PHRASES):
        return ""
    # Prompt matnini qaytarib yuborilishini bloklash
    if any(marker in tl for marker in _STT_PROMPT_MARKERS):
        return ""
    if not re.search(r"[a-zA-Zа-яА-Яa-zA-ZўқғҳÀ-ÿ]", t):
        return ""
    return t


async def stt(wav_bytes: bytes) -> str:
    """Gemini cloud STT — uz/ru/en auto-detect."""
    if not _gemini_key:
        raise RuntimeError("Gemini API key topilmadi config.yaml da")

    audio_b64 = base64.b64encode(wav_bytes).decode()
    payload = {
        "contents": [{
            "parts": [
                {"text": (
                    "Listen to this audio. Return ONLY the spoken words as text. "
                    "If no speech: return empty string. "
                    "Language may be Uzbek, Russian or English. No explanations."
                )},
                {"inlineData": {"mimeType": "audio/wav", "data": audio_b64}},
            ]
        }],
        "generationConfig": {"temperature": 0},
    }
    t0 = time.monotonic()
    last_err = None
    for attempt in range(3):  # 503 da 2 marta qayta urinish
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{_gemini_model}:generateContent?key={_gemini_key}",
                    json=payload,
                )
                resp.raise_for_status()
            break
        except httpx.HTTPStatusError as e:
            last_err = e
            if e.response.status_code == 503 and attempt < 2:
                await asyncio.sleep(0.8)
                continue
            raise
    else:
        raise last_err

    data = resp.json()
    # Robust parsing — response tuzilishi har doim bir xil emas
    try:
        candidates = data.get("candidates", [])
        if not candidates:
            return ""
        content = candidates[0].get("content", {})
        parts = content.get("parts", [])
        if not parts:
            return ""
        text = parts[0].get("text", "").strip()
    except (KeyError, IndexError, TypeError):
        logger.warning("stt_parse_error", raw=str(data)[:200])
        return ""

    logger.info("stt_done", ms=int((time.monotonic() - t0) * 1000), text=text[:60])
    return _clean_stt(text)


# ── LLM — Gemini streaming ────────────────────────────────────────────────────

_BASE = "https://generativelanguage.googleapis.com/v1beta"


async def llm_stream(prompt: str, system: str = _SYSTEM_PROMPT):
    """Yield text chunks from Gemini SSE stream."""
    payload = {
        "contents":          [{"parts": [{"text": prompt}], "role": "user"}],
        "systemInstruction": {"parts": [{"text": system}]},
        "generationConfig":  {
            "maxOutputTokens": 80,
            "temperature":     0.3,
            "thinkingConfig":  {"thinkingBudget": 0},
        },
    }
    url = f"{_BASE}/models/{_gemini_model}:streamGenerateContent?key={_gemini_key}&alt=sse"
    last_err = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5, read=15, write=5, pool=5)) as client:
                async with client.stream("POST", url, json=payload) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        raw = line[6:].strip()
                        if not raw or raw == "[DONE]":
                            continue
                        try:
                            d = json.loads(raw)
                            text = d["candidates"][0]["content"]["parts"][0].get("text", "")
                            if text:
                                yield text
                        except (KeyError, IndexError, json.JSONDecodeError):
                            continue
            return  # muvaffaqiyatli tugadi
        except httpx.HTTPStatusError as e:
            last_err = e
            if e.response.status_code in (503, 429) and attempt < 2:
                await asyncio.sleep(1.5)
                continue
            raise
        except Exception as e:
            last_err = e
            if attempt < 2:
                await asyncio.sleep(1.0)
                continue
            raise
    if last_err:
        raise last_err


# ── TTS — edge-tts streaming → ffmpeg pipe → aplay ───────────────────────────
#
#  Avval (v1):  edge-tts → full MP3 file → ffmpeg → WAV file → aplay
#               Birinchi ovoz: ~800-1200ms
#
#  Hozir (v2):  edge-tts WebSocket → MP3 chunks → ffmpeg stdin (pipe)
#               → PCM stdout → aplay stdin (pipe)
#               Birinchi ovoz: ~150-250ms (birinchi chunk kelishi bilan)

import edge_tts  # noqa: E402

_current_aplay: subprocess.Popen | None = None


def stop_speaking():
    global _current_aplay
    if _current_aplay and _current_aplay.poll() is None:
        _current_aplay.terminate()
        try:
            _current_aplay.wait(0.5)
        except subprocess.TimeoutExpired:
            _current_aplay.kill()
    _current_aplay = None


async def tts_stream(text: str, lang: str = "uz"):
    """Stream TTS: edge-tts → ffmpeg (MP3→PCM) → aplay. Birinchi ovoz ~200ms."""
    global _current_aplay

    if not text.strip():
        return

    voice, pitch, rate = _TTS_VOICES.get(lang, _TTS_VOICES["uz"])
    comm = edge_tts.Communicate(text, voice, pitch=pitch, rate=rate)

    ff = subprocess.Popen(
        ["ffmpeg", "-loglevel", "quiet", "-i", "pipe:0",
         "-f", "s16le", "-ar", str(_SAMPLE_RATE), "-ac", "1", "pipe:1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    ap = subprocess.Popen(
        ["aplay", "-D", _ALSA_OUTPUT, "-f", "S16_LE",
         "-r", str(_SAMPLE_RATE), "-c", "1", "-"],
        stdin=ff.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ff.stdout.close()
    _current_aplay = ap

    try:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                try:
                    ff.stdin.write(chunk["data"])
                except BrokenPipeError:
                    break
    finally:
        try:
            ff.stdin.close()
        except Exception:
            pass
        await asyncio.to_thread(ff.wait, timeout=5)
        await asyncio.to_thread(ap.wait, timeout=10)
        _current_aplay = None


async def tts_stream_full(text: str, lang: str = "uz"):
    """To'liq matnni BITTA ffmpeg/aplay orqali o'tkazish (gap boshiga overhead yo'q).

    Bir nechta gapdan iborat uzoq javoblar uchun tez ishlaydi.
    """
    global _current_aplay

    text = text.strip()
    if not text:
        return

    voice, pitch, rate = _TTS_VOICES.get(lang, _TTS_VOICES["uz"])
    comm = edge_tts.Communicate(text, voice, pitch=pitch, rate=rate)

    ff = subprocess.Popen(
        ["ffmpeg", "-loglevel", "quiet", "-i", "pipe:0",
         "-f", "s16le", "-ar", str(_SAMPLE_RATE), "-ac", "1", "pipe:1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    ap = subprocess.Popen(
        ["aplay", "-D", _ALSA_OUTPUT, "-f", "S16_LE",
         "-r", str(_SAMPLE_RATE), "-c", "1", "-"],
        stdin=ff.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ff.stdout.close()
    _current_aplay = ap

    try:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                try:
                    ff.stdin.write(chunk["data"])
                except BrokenPipeError:
                    break
    finally:
        try:
            ff.stdin.close()
        except Exception:
            pass
        await asyncio.to_thread(ff.wait, timeout=5)
        await asyncio.to_thread(ap.wait, timeout=10)
        _current_aplay = None


# ── Audio recording — Push-to-Talk ───────────────────────────────────────────
#
#  1-Enter → yozish boshlanadi
#  2-Enter → yozish to'xtatiladi va STT ga yuboriladi
#
#  VAD yo'q → qisqa so'zlar ("Parij", "bir") ham to'liq yoziladi

def _pcm_to_wav(frames: list[bytes]) -> bytes:
    """Raw PCM frames list → WAV bytes (gain normalization bilan)."""
    if not frames:
        return b""
    raw = b"".join(frames)
    s = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    rms = float(np.sqrt(np.mean(s ** 2)))
    if 0 < rms < 2000:
        gain = min(4000.0 / (rms + 1e-6), 30.0)
        s = np.clip(s * gain, -32767, 32767)
        raw = s.astype(np.int16).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_SAMPLE_RATE)
        wf.writeframes(raw)
    return buf.getvalue()


async def record_ptt() -> bytes:
    """Push-to-talk: yozadi, Enter bosilgunicha to'xtamaydi."""
    chunk_bytes = int(_SAMPLE_RATE * 0.08) * 2   # 80ms chunks
    stop_flag   = threading.Event()
    frames: list[bytes] = []

    proc = subprocess.Popen(
        ["arecord", "-D", _ALSA_INPUT, "-f", "S16_LE",
         "-r", str(_SAMPLE_RATE), "-c", "1", "-q", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )

    def _record_thread():
        while not stop_flag.is_set():
            try:
                chunk = proc.stdout.read(chunk_bytes)
                if chunk:
                    frames.append(chunk)
            except Exception:
                break

    rec_thread = threading.Thread(target=_record_thread, daemon=True)
    rec_thread.start()

    # Web stop signalini tozalash
    if _ss:
        _ss.stop_recording.clear()

    # Web stop eventini kuzatuvchi
    web_stop_ev = asyncio.Event()
    def _watch_web_stop():
        if _ss:
            _ss.stop_recording.wait()
            asyncio.get_running_loop().call_soon_threadsafe(web_stop_ev.set)
    threading.Thread(target=_watch_web_stop, daemon=True).start()

    try:
        if _BUTTON and _BTN_REL_Q:
            print("  🎤 Gapiring... [qo'yib yuboring = to'xtat]", flush=True)
            # Oldingi release eventlarini tozalash (press bilan birga kelgan)
            await asyncio.sleep(0.05)   # gpiozero bounce settle
            while not _BTN_REL_Q.empty():
                try: _BTN_REL_Q.get_nowait()
                except Exception: break
            # Yangi release kutish
            rel_task = asyncio.create_task(_BTN_REL_Q.get())
            web_task = asyncio.create_task(web_stop_ev.wait())
            done, pending = await asyncio.wait(
                [rel_task, web_task], return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
        else:
            stdin_task = asyncio.create_task(
                asyncio.to_thread(input, "  🎤 Gapiring... [Enter = to'xtat] "))
            web_task = asyncio.create_task(web_stop_ev.wait())
            done, pending = await asyncio.wait(
                [stdin_task, web_task], return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
    finally:
        stop_flag.set()
        proc.terminate()
        try:
            await asyncio.to_thread(lambda: proc.wait(timeout=2))
        except subprocess.TimeoutExpired:
            proc.kill()
        await asyncio.to_thread(lambda: rec_thread.join(timeout=3))

    return _pcm_to_wav(frames)


# ── YouTube Music ─────────────────────────────────────────────────────────────
#
#  yt-dlp  → audio URL (YouTube search)
#  ffmpeg  → audio decode → raw PCM
#  aplay   → speaker
#
#  "Shahzoda qo'shig'ini qo'yib ber" → play
#  "to'xtat" / "stop"               → stop

_MUSIC_FF:    subprocess.Popen | None = None   # ffmpeg jarayoni
_MUSIC_APLAY: subprocess.Popen | None = None   # aplay jarayoni

_MUSIC_PLAY_RE = re.compile(
    # O'zbek
    r"\b(qo['']shiq|kuy|musiqa|yutub|youtube|yt)\b"
    r"|\b(qo['']yib\s*ber|qo['']y|ijro\s*et|boshlat|chalish)\b"
    # Rus
    r"|\b(поставь|включи|запусти|воспроизведи|сыграй|поиграй)\b"
    r"|\b(музык|песн|трек|клип)\b"
    # Ingliz
    r"|\b(play|song|music|youtube|yt)\b",
    re.I,
)
_MUSIC_STOP_RE = re.compile(
    # O'zbek
    r"^\s*(to['']xtat|bas|yetadi|jim\s*bo['']l|pauza)\b"
    # Rus
    r"|^\s*(останови|стоп|выключи|хватит|следующий)\b"
    # Ingliz
    r"|^\s*(stop|pause|next|skip)\b",
    re.I,
)


def is_music_request(text: str) -> bool:
    return bool(_MUSIC_PLAY_RE.search(text))


def is_stop_music(text: str) -> bool:
    return bool(_MUSIC_STOP_RE.search(text))


_MUSIC_YTDLP: subprocess.Popen | None = None   # yangi: yt-dlp jarayoni


def stop_music():
    global _MUSIC_YTDLP, _MUSIC_FF, _MUSIC_APLAY
    for proc in (_MUSIC_APLAY, _MUSIC_FF, _MUSIC_YTDLP):
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
    _MUSIC_YTDLP = _MUSIC_FF = _MUSIC_APLAY = None


async def play_youtube(query: str):
    """YouTube dan qo'shiq: yt-dlp → ffmpeg → aplay (to'g'ridan pipe).

    Avvalgi yondashuv: --get-url → URL → ffmpeg
      Muammo: YouTube URL tokeni tez eskiradi → musiqa o'rtada to'xtaydi.

    Yangi yondashuv: yt-dlp stdout → ffmpeg stdin → aplay stdin
      yt-dlp o'zi YouTube bilan muloqot qiladi, URL eskirish muammosi yo'q.
    """
    global _MUSIC_YTDLP, _MUSIC_FF, _MUSIC_APLAY
    stop_music()

    lang = _detect_lang(query)
    _msg = {"uz": f"Qidirmoqdaman: {query}", "ru": f"Ищу: {query}", "en": f"Searching: {query}"}
    await _play_beep_async()
    await tts_stream_full(_msg.get(lang, _msg["uz"]), lang)

    # 1. yt-dlp: audio ma'lumotini stdout ga yozadi (URL emas, to'g'ridan data)
    _MUSIC_YTDLP = subprocess.Popen(
        [_YTDLP,
         "--no-playlist", "--no-part",
         "-f", "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best",
         "-o", "-",                  # stdout ga yoz
         f"ytsearch1:{query}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,     # xatolarni ko'rish uchun
    )

    # 2. ffmpeg: har qanday audio formatni PCM ga o'giradi
    _MUSIC_FF = subprocess.Popen(
        ["ffmpeg", "-loglevel", "quiet",
         "-i", "pipe:0",
         "-f", "s16le", "-ar", str(_SAMPLE_RATE), "-ac", "1",
         "pipe:1"],
        stdin=_MUSIC_YTDLP.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    _MUSIC_YTDLP.stdout.close()   # ffmpeg owns the read end

    # 3. aplay: PCM → speaker (background)
    _MUSIC_APLAY = subprocess.Popen(
        ["aplay", "-D", _ALSA_OUTPUT, "-f", "S16_LE",
         "-r", str(_SAMPLE_RATE), "-c", "1", "-"],
        stdin=_MUSIC_FF.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _MUSIC_FF.stdout.close()

    logger.info("music_pipeline_started", query=query)

    # Background da yt-dlp HAQIQIY xatolarini kuzat
    def _watch_ytdlp():
        for raw in _MUSIC_YTDLP.stderr:
            # \r bilan ajratilgan progress qatorlarini chiqarib tashlash
            last = raw.decode("utf-8", errors="ignore").rsplit("\r", 1)[-1].strip()
            if last and re.search(r"\bERROR\b|Unable to|Failed to", last):
                logger.warning("ytdlp_error", msg=last[:120])
    threading.Thread(target=_watch_ytdlp, daemon=True).start()


async def _extract_query(text: str) -> str:
    """Foydalanuvchi so'rovidan qo'shiq nomini LLM bilan ajratib olish."""
    full = ""
    async for chunk in llm_stream(
        text,
        system=(
            "Extract ONLY the artist or song name from this music request. "
            "Do NOT include assistant names like Bender, Alisa, Siri, etc. "
            "Return 1-5 words maximum. Examples:\n"
            "Bender Miyagi qoshigini qoyib ber → Miyagi\n"
            "Bender bochalar guruhi boyvachcha qoshigini qoy → Bochalar guruhi boyvachcha\n"
            "Postavy muzyku Mona i Ardan → Mona Ardan\n"
            "play Adele Hello → Adele Hello\n"
            "No extra text, no punctuation."
        ),
    ):
        full += chunk
    result = full.strip().strip("\"'.,")
    # Assistent nomini boshidan olib tashlash (fallback)
    result = re.sub(r"^(bender|alisa|siri|alexa)\s+", "", result, flags=re.I)
    return result



# ── Toshkent soat/sana (UTC+5) — LLM ga bormaydi ────────────────────────────

_TZ_TSH = timezone(timedelta(hours=5))   # Asia/Tashkent = UTC+5

_TIME_RE = re.compile(
    # O'zbek — "soat necha", "soat nechida", "hozir soat", "necha soat"
    r"soat\s*nech|nech\w*\s*soat|hozir\s*soat|vaqt\s*nech|saat\s*nech"
    # Rus — "который час", "сколько времени", "текущее время",
    #        "скажи время/час", "скажи текущее время"
    r"|который\s*час|сколько\s*врем\w*"
    r"|текущ\w*\s+врем\w*|врем\w*\s+текущ\w*"
    r"|скажи\s+(\w+\s+)?(врем\w*|час\w*)"
    r"|врем\w*\s*сейчас|сейчас\s*час"
    # Ingliz
    r"|what\s+time|what'?s\s+the\s+time|current\s+time",
    re.I,
)
_DATE_RE = re.compile(
    # O'zbek — "bugun qaysi kun", "qaysi kun", "sana"
    r"bugun\s*qaysi|qaysi\s*kun|qanday\s*kun|sana\s*nech|bugun\s*nech"
    # Rus — "какое число", "какой день", "сегодня дата"
    r"|какое\s*число|какой\s*сегодня|сегодня\s*какое|какое\s*сегодня"
    r"|скажи\s+дат\w*|дата\s*сегодня"
    # Ingliz — "what day", "today's date"
    r"|what\s+(day|date)|today'?s?\s*(date|day)|current\s+date",
    re.I,
)

_WEEKDAYS = {
    "uz": ["Dushanba","Seshanba","Chorshanba","Payshanba","Juma","Shanba","Yakshanba"],
    "ru": ["Понедельник","Вторник","Среда","Четверг","Пятница","Суббота","Воскресенье"],
    "en": ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"],
}
_MONTHS = {
    "uz": ["yanvar","fevral","mart","aprel","may","iyun",
           "iyul","avgust","sentabr","oktabr","noyabr","dekabr"],
    "ru": ["января","февраля","марта","апреля","мая","июня",
           "июля","августа","сентября","октября","ноября","декабря"],
    "en": ["January","February","March","April","May","June",
           "July","August","September","October","November","December"],
}


def _time_response(lang: str) -> str:
    now = datetime.now(_TZ_TSH)
    h, m = now.hour, now.minute
    if lang == "ru":
        return f"Сейчас {h}:{m:02d}."
    if lang == "en":
        period = "AM" if h < 12 else "PM"
        return f"It's {h % 12 or 12}:{m:02d} {period}."
    return f"Hozir soat {h}:{m:02d}."


def _date_response(lang: str) -> str:
    now  = datetime.now(_TZ_TSH)
    wd   = now.weekday()   # 0=Monday
    d, mo = now.day, now.month - 1
    if lang == "ru":
        return f"Сегодня {_WEEKDAYS['ru'][wd]}, {d} {_MONTHS['ru'][mo]}."
    if lang == "en":
        return f"Today is {_WEEKDAYS['en'][wd]}, {_MONTHS['en'][mo]} {d}."
    return f"Bugun {_WEEKDAYS['uz'][wd]}, {d}-{_MONTHS['uz'][mo]}."


def fast_intent(text: str) -> str | None:
    """LLM ga bormay tez javob. None = oddiy savol, LLM ga yuborsin."""
    lang = _detect_lang(text)
    if _TIME_RE.search(text):
        return _time_response(lang)
    if _DATE_RE.search(text):
        return _date_response(lang)
    return None


# ── LLM + TTS pipeline ────────────────────────────────────────────────────────

_SENT_RE = re.compile(r'(?<=[.!?…])\s+')


async def respond(text: str):
    """STT matni → LLM stream → to'liq javob TTS.

    LLM stream bilan barcha javobni yig'ib, ding signal bilan BITTA tts_stream_full
    chaqiramiz — shunda rus javobida rus ovozi, o'zbek javobida o'zbek ovozi ishlaydi
    va ffmpeg/aplay bir marta ochiladi (har gap uchun emas).
    """
    t0 = time.monotonic()
    full = ""

    async for chunk in llm_stream(text):
        full += chunk

    full = re.sub(r"^(Bender|Alisa|Assistant)\s*:\s*", "", full, flags=re.I).strip()

    if not full:
        return

    logger.info("llm_done_ms", ms=int((time.monotonic() - t0) * 1000), text=full[:60])
    if _ss: await _ss.broadcast({"last_response": full})

    # LLM javobining TILINI aniqlaymiz — bu TTS ovozini belgilaydi
    resp_lang = _detect_lang(full)

    await _play_beep_async()
    await tts_stream_full(full, resp_lang)

    logger.info("turn_done", total_ms=int((time.monotonic() - t0) * 1000))


# ── Button trigger ────────────────────────────────────────────────────────────

def _drain_stdin():
    """Stdin bufferida qolgan barcha ma'lumotni tozalash."""
    try:
        while select.select([sys.stdin], [], [], 0.0)[0]:
            os.read(sys.stdin.fileno(), 4096)
    except Exception:
        pass


def _music_is_playing() -> bool:
    return _MUSIC_APLAY is not None and _MUSIC_APLAY.poll() is None


# Knopka uchun asyncio.Queue — press va release alohida queue
_BTN_ALOOP:   asyncio.AbstractEventLoop | None = None
_BTN_QUEUE:   asyncio.Queue | None = None   # press queue — main() da yaratiladi
_BTN_REL_Q:   asyncio.Queue | None = None   # release queue


def _btn_press_cb():
    if _BTN_ALOOP and _BTN_QUEUE:
        try:
            _BTN_ALOOP.call_soon_threadsafe(_BTN_QUEUE.put_nowait, 1)
        except Exception:
            pass


def _btn_release_cb():
    if _BTN_ALOOP and _BTN_REL_Q:
        try:
            _BTN_ALOOP.call_soon_threadsafe(_BTN_REL_Q.put_nowait, 1)
        except Exception:
            pass


if _BUTTON:
    _BUTTON.when_pressed  = _btn_press_cb
    _BUTTON.when_released = _btn_release_cb


async def _btn_wait() -> None:
    """Queue dan keyingi button press ni oladi — stale presslarni o'tkazib yuboradi."""
    # STT/LLM/TTS ishlayotganda bo'lgan presslarni tozalash
    await asyncio.sleep(0.1)
    while not _BTN_QUEUE.empty():
        try: _BTN_QUEUE.get_nowait()
        except Exception: break
    # Haqiqiy keyingi press
    await _BTN_QUEUE.get()


async def _wait_start() -> str:
    """Knopka, Enter yoki web trigger bosilguncha kutadi."""
    print("\n  [● knopka / web / Enter = gapirish] ", end="", flush=True)

    tasks = []

    if _ss and _ss.action_queue:
        tasks.append(asyncio.create_task(_ss.action_queue.get(), name="web"))

    if _BUTTON and _BTN_QUEUE:
        tasks.append(asyncio.create_task(_btn_wait(), name="btn"))
    else:
        _drain_stdin()
        tasks.append(asyncio.create_task(
            asyncio.to_thread(sys.stdin.readline), name="stdin"))

    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()

    finished = next(iter(done))
    name = finished.get_name()

    if name == "web":
        return finished.result()

    if name == "stdin":
        cmd = finished.result().strip().lower()
        if cmd in {"s", "stop", "to'xtat", "toxtat"}:
            return "stop_music"
        return "go"

    # Button pressed
    if _music_is_playing():
        return "stop_music"
    return "go"


# ── Ding beep ─────────────────────────────────────────────────────────────────

def _play_beep():
    for name in ["ding.wav", "beep16k.wav", "beep.wav"]:
        p = ROOT / name
        if p.exists():
            subprocess.Popen(
                ["aplay", "-D", _ALSA_OUTPUT, str(p)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ).wait(timeout=3)
            return


async def _play_beep_async():
    await asyncio.to_thread(_play_beep)


# ── Main loop ─────────────────────────────────────────────────────────────────

async def main():
    if not _gemini_key:
        print("XATO: config.yaml da gemini api_key topilmadi!")
        return

    # Shared state queue yaratish
    if _ss:
        _ss.action_queue = asyncio.Queue()

    # Button queues — loop ma'lum bo'lgandan keyin yaratiladi
    global _BTN_ALOOP, _BTN_QUEUE, _BTN_REL_Q
    _BTN_ALOOP = asyncio.get_running_loop()
    _BTN_QUEUE = asyncio.Queue()
    _BTN_REL_Q = asyncio.Queue()

    # Web UI (aiohttp) — background da ishga tushadi
    try:
        from web_ui import start_web
        await start_web()
    except Exception as _web_err:
        print(f"[web_ui] yuklanmadi: {_web_err}")

    print(f"  Gemini model : {_gemini_model}")
    print(f"  TTS ovoz     : {_TTS_VOICES['uz'][0]}")
    print(f"  Mic          : {_ALSA_INPUT}")
    print(f"  Speaker      : {_ALSA_OUTPUT}")
    print(f"  Log fayl     : {_LOG_FILE}")
    print(f"  OLED ekran   : {'ulandi (0x3C)' if _DISPLAY and _DISPLAY._ok else 'yoq'}")

    if _DISPLAY:
        _DISPLAY.start(refresh_sec=2.0)
    _disp_state("idle")

    if _BUTTON:
        print("\n  ╔═════════════════════════════════════════════╗")
        print("  ║  Qo'shiq o'ynayotganda:                     ║")
        print("  ║    ● knopka bir marta  → qo'shiqni o'chir   ║")
        print("  ║  Qo'shiq yo'q:                              ║")
        print("  ║    ● bosib turing      → gapirish           ║")
        print("  ║    ● qo'yib yuboring  → yuborish            ║")
        print(f"  ║  GPIO{BUTTON_GPIO_PIN}(pin11)→GND(pin9) | Ctrl+C=stop ║")
        print("  ╚═════════════════════════════════════════════╝")
    else:
        print("\n  ╔═════════════════════════════════════════════╗")
        print("  ║  Enter       → gapirish                     ║")
        print("  ║  Enter (stop)→ to'xtatish va yuborish       ║")
        print("  ║  s + Enter   → musiqa to'xtatish            ║")
        print("  ╚═════════════════════════════════════════════╝")

    while True:
        try:
            action = await _wait_start()
        except (KeyboardInterrupt, EOFError):
            stop_music()
            print("\nCtrl+C — to'xtatildi.")
            break

        if action == "stop_music":
            stop_music()
            if _ss: await _ss.broadcast({"music_playing": False, "music_query": "", "status": "idle"})
            print("  ♪ Musiqa to'xtatildi.\n")
            continue

        # Web dan musiqa buyrug'i: 'play:<query>'
        if isinstance(action, str) and action.startswith("play:"):
            query = action[5:].strip()
            if query:
                print(f"  🎵 Web musiqa: {query}", flush=True)
                _disp_state("playing")
                if _ss: await _ss.broadcast({"music_playing": True, "music_query": query})
                await play_youtube(query)
            continue

        # Web dan matn buyrug'i: 'text:<matn>' — STT ni o'tkazib yuboradi
        if isinstance(action, str) and action.startswith("text:"):
            text = action[5:].strip()
            if not text:
                continue
            print(f"\n  [Web] Siz: {text}")
            _disp_stt(text)
            if _ss: await _ss.broadcast({"last_stt": text, "status": "thinking"})
            _disp_state("thinking")
            lang = _detect_lang(text)

            if _OFFLINE_ON_RE.search(text):
                _set_offline(True)
                reply = _OFFLINE_REPLIES["on"].get(lang, _OFFLINE_REPLIES["on"]["uz"])
                await _play_beep_async(); await tts_stream_full(reply, lang)
                if _ss: await _ss.broadcast({"offline": True, "status": "idle"})
            elif _OFFLINE_OFF_RE.search(text):
                _set_offline(False)
                reply = _OFFLINE_REPLIES["off"].get(lang, _OFFLINE_REPLIES["off"]["uz"])
                await _play_beep_async(); await tts_stream_full(reply, lang)
                if _ss: await _ss.broadcast({"offline": False, "status": "idle"})
            elif smart_cmd := parse_smart_home_cmd(text):
                reply = await asyncio.to_thread(execute_smart_cmd, smart_cmd)
                print(f"  Bender: {reply}")
                await _play_beep_async(); await tts_stream_full(reply, _detect_lang(reply))
            elif quick := fast_intent(text):
                await _play_beep_async(); await tts_stream_full(quick, _detect_lang(quick))
            elif is_stop_music(text):
                stop_music()
                msg = {"uz": "To'xtatildi.", "ru": "Остановлено.", "en": "Stopped."}.get(lang, "To'xtatildi.")
                await _play_beep_async(); await tts_stream_full(msg, lang)
                if _ss: await _ss.broadcast({"music_playing": False, "status": "idle"})
            elif is_music_request(text):
                if _OFFLINE_MODE:
                    reply = _OFFLINE_REPLIES["blocked_music"].get(lang, _OFFLINE_REPLIES["blocked_music"]["uz"])
                    await _play_beep_async(); await tts_stream_full(reply, lang)
                else:
                    query = await _extract_query(text) or text
                    _disp_state("playing")
                    if _ss: await _ss.broadcast({"music_playing": True, "music_query": query})
                    await play_youtube(query)
            else:
                if _OFFLINE_MODE:
                    reply = _OFFLINE_REPLIES["blocked_llm"].get(lang, _OFFLINE_REPLIES["blocked_llm"]["uz"])
                    await _play_beep_async(); await tts_stream_full(reply, lang)
                else:
                    await respond(text)
                    if _ss: await _ss.broadcast({"last_response": _ss.state.get("last_response", ""), "status": "idle"})
            _disp_state("idle")
            print()
            continue

        # Yozish boshlanadi
        print("  ● Yozilmoqda...", flush=True)
        _disp_state("listening")
        await _play_beep_async()

        t_rec = time.monotonic()
        audio = await record_ptt()

        if not audio:
            print("  (bo'sh)\n")
            _disp_state("idle")
            continue

        rec_ms = int((time.monotonic() - t_rec) * 1000)
        print(f"  ({rec_ms}ms yozildi) → STT...", end="", flush=True)
        _disp_state("thinking")

        try:
            text = await stt(audio)
        except Exception as e:
            print(f" STT xato: {e}\n")
            _disp_state("error")
            await asyncio.sleep(1)
            _disp_state("idle")
            continue

        if not text:
            print(" (bo'sh)\n")
            _disp_state("idle")
            continue

        print(f"\n  Siz: {text}")
        _disp_stt(text)
        if _ss: await _ss.broadcast({"last_stt": text})

        lang = _detect_lang(text)

        # 0. Offline / online rejim toggle
        if _OFFLINE_ON_RE.search(text):
            _set_offline(True)
            reply = _OFFLINE_REPLIES["on"].get(lang, _OFFLINE_REPLIES["on"]["uz"])
            print(f"  [OFFLINE] {reply}")
            await _play_beep_async()
            await tts_stream_full(reply, lang)
            if _ss: await _ss.broadcast({"offline": True, "status": "idle"})
            _disp_state("idle")

        elif _OFFLINE_OFF_RE.search(text):
            _set_offline(False)
            reply = _OFFLINE_REPLIES["off"].get(lang, _OFFLINE_REPLIES["off"]["uz"])
            print(f"  [ONLINE] {reply}")
            await _play_beep_async()
            await tts_stream_full(reply, lang)
            if _ss: await _ss.broadcast({"offline": False, "status": "idle"})
            _disp_state("idle")

        # 1. Smart home — offline da ham ishlaydi
        elif smart_cmd := parse_smart_home_cmd(text):
            print(f"  🏠 Smart home: {smart_cmd}")
            _disp_state("thinking")
            # execute_smart_cmd ichida time.sleep(1.5) bor — thread da bajariamiz
            reply = await asyncio.to_thread(execute_smart_cmd, smart_cmd)
            print(f"  Bender: {reply}")
            await _play_beep_async()
            await tts_stream_full(reply, _detect_lang(reply))
            _disp_state("idle")

        # 2. Tez javoblar: soat, sana — offline da ham ishlaydi
        elif quick := fast_intent(text):
            print(f"  Bender: {quick}")
            await _play_beep_async()
            await tts_stream_full(quick, _detect_lang(quick))
            _disp_state("idle")

        # 3. Musiqa to'xtatish — offline da ham
        elif is_stop_music(text):
            stop_music()
            msg = {"uz": "To'xtatildi.", "ru": "Остановлено.", "en": "Stopped."}.get(lang, "To'xtatildi.")
            await _play_beep_async()
            await tts_stream_full(msg, lang)
            _disp_state("idle")

        # 4. Musiqa — OFFLINE DA BLOKLANGAN
        elif is_music_request(text):
            if _OFFLINE_MODE:
                reply = _OFFLINE_REPLIES["blocked_music"].get(lang, _OFFLINE_REPLIES["blocked_music"]["uz"])
                print(f"  [OFFLINE bloklangan] {reply}")
                await _play_beep_async()
                await tts_stream_full(reply, lang)
                _disp_state("idle")
            else:
                print("  🎵 YouTube...", flush=True)
                _disp_state("playing")
                query = await _extract_query(text)
                if not query:
                    query = text
                if _ss: await _ss.broadcast({"music_playing": True, "music_query": query})
                await play_youtube(query)

        # 5. LLM — OFFLINE DA BLOKLANGAN
        else:
            if _OFFLINE_MODE:
                reply = _OFFLINE_REPLIES["blocked_llm"].get(lang, _OFFLINE_REPLIES["blocked_llm"]["uz"])
                print(f"  [OFFLINE bloklangan] {reply}")
                await _play_beep_async()
                await tts_stream_full(reply, lang)
                _disp_state("idle")
            else:
                print("  Bender: ", end="", flush=True)
                _disp_state("thinking")
                try:
                    await respond(text)
                    if _ss: await _ss.broadcast({"last_response": _ss.state.get("last_response",""), "status": "idle"})
                except Exception as _e:
                    lang2 = _detect_lang(text)
                    _err = {"uz": "Kechirasiz, xatolik yuz berdi.", "ru": "Извините, произошла ошибка.", "en": "Sorry, an error occurred."}.get(lang2, "Kechirasiz, xatolik yuz berdi.")
                    logger.warning("respond_error", err=str(_e)[:80])
                    await _play_beep_async()
                    await tts_stream_full(_err, lang2)
            _disp_state("idle")

        print()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nTo'xtatildi.")
    finally:
        stop_music()
        if _DISPLAY:
            _DISPLAY.stop()
