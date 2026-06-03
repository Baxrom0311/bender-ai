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
import subprocess
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np
import structlog
import yaml

ROOT = Path(__file__).parent.parent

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
_ALSA_INPUT  = CFG.get("audio", {}).get("input_device_name", "") or "plughw:0,0"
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
    "Sen Bender — aqlli yordamchisan. "
    "Har qanday savolga javob ber: bilim, hisob, tarjima, maslahat, suhbat. "
    "Foydalanuvchi qaysi tilda gapirsa, shu tilda javob ber. "
    "Javob 1-2 gap, qisqa va aniq."
)

logger = structlog.get_logger()

# ── Language detection ────────────────────────────────────────────────────────

_CYR  = re.compile(r'[а-яёА-ЯЁ]')
_LAT  = re.compile(r'[a-zA-Z]')
_UZB  = re.compile(r"\b(nima|qanday|nech|men|sen|bu|va|ham|uchun|bilan|kerak|yo'q|bor|qil|ber|ayt)\b", re.I)


def _detect_lang(text: str) -> str:
    cyr = len(_CYR.findall(text))
    lat = len(_LAT.findall(text))
    if cyr > lat * 1.5:
        return "ru"
    if _UZB.search(text) or (lat > cyr):
        return "uz"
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
            "maxOutputTokens": 200,
            "temperature":     0.4,
            "thinkingConfig":  {"thinkingBudget": 0},
        },
    }
    url = f"{_BASE}/models/{_gemini_model}:streamGenerateContent?key={_gemini_key}&alt=sse"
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

    # ffmpeg: stdin=MP3 stream → stdout=raw PCM s16le 16kHz
    ff = subprocess.Popen(
        ["ffmpeg", "-loglevel", "quiet", "-i", "pipe:0",
         "-f", "s16le", "-ar", str(_SAMPLE_RATE), "-ac", "1", "pipe:1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    # aplay: stdin=PCM → speaker
    ap = subprocess.Popen(
        ["aplay", "-D", _ALSA_OUTPUT, "-f", "S16_LE",
         "-r", str(_SAMPLE_RATE), "-c", "1", "-"],
        stdin=ff.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ff.stdout.close()  # ap owns the read end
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


# ── Audio recording — VAD (arecord subprocess) ────────────────────────────────

def record_until_silence(
    max_sec: float = 12.0,
    silence_ms: int = 650,
    start_timeout_sec: float = 7.0,
    energy_threshold_rms: float = 0.004,
) -> bytes:
    """arecord → VAD → WAV bytes. Silence detection real-time."""
    chunk_ms       = 80
    chunk_samples  = int(_SAMPLE_RATE * chunk_ms / 1000)
    chunk_bytes    = chunk_samples * 2
    sil_needed     = silence_ms // chunk_ms
    timeout_chunks = int(start_timeout_sec * 1000 / chunk_ms)
    max_chunks     = int(max_sec * 1000 / chunk_ms)
    thr_raw        = energy_threshold_rms * 32768.0

    proc = subprocess.Popen(
        ["arecord", "-D", _ALSA_INPUT, "-f", "S16_LE",
         "-r", str(_SAMPLE_RATE), "-c", "1", "-q", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )

    frames, sil_count, speech_started, n = [], 0, False, 0
    try:
        while n < max_chunks:
            chunk = proc.stdout.read(chunk_bytes)
            if not chunk or len(chunk) < chunk_bytes:
                break
            n += 1
            samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(samples ** 2)))

            if not speech_started:
                if rms > thr_raw:
                    speech_started = True
                    frames.append(chunk)
                elif n > timeout_chunks:
                    break
            else:
                frames.append(chunk)
                if rms <= thr_raw:
                    sil_count += 1
                    if sil_count >= sil_needed:
                        break
                else:
                    sil_count = 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    if not frames:
        return b""

    raw = b"".join(frames)

    # Software gain if signal is weak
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


# ── LLM + TTS pipeline: sentence streaming ───────────────────────────────────

_SENT_RE = re.compile(r'(?<=[.!?…])\s+')
_MEMORY: list[dict] = []   # [{role, content}]
_MAX_MEM = 6               # oxirgi N xabar


async def respond(text: str):
    """STT matni → LLM stream → sentence-by-sentence TTS stream."""
    lang = _detect_lang(text)

    # Xotirani yangilash
    _MEMORY.append({"role": "user", "content": text})
    if len(_MEMORY) > _MAX_MEM:
        _MEMORY.pop(0)

    # Context qurish
    ctx_parts = [f"{'Foydalanuvchi' if m['role']=='user' else 'Bender'}: {m['content']}"
                 for m in _MEMORY[:-1]]
    prompt = "\n".join(ctx_parts + [f"Foydalanuvchi: {text}"]) if ctx_parts else text

    t0 = time.monotonic()
    buf = ""
    full = ""
    first_audio = True

    async def _play(sentence: str):
        nonlocal first_audio
        if first_audio:
            logger.info("first_audio_ms", ms=int((time.monotonic() - t0) * 1000))
            first_audio = False
            await _play_beep_async()   # ← javobdan oldin ding
        await tts_stream(sentence, lang)

    play_task: asyncio.Task | None = None

    async for chunk in llm_stream(prompt):
        buf  += chunk
        full += chunk

        parts = _SENT_RE.split(buf)
        if len(parts) > 1:
            for sent in parts[:-1]:
                sent = sent.strip()
                if sent and len(sent.split()) >= 2:
                    if play_task:
                        await play_task
                    play_task = asyncio.create_task(_play(sent))
            buf = parts[-1]

    # Qolgan matn
    if buf.strip():
        if play_task:
            await play_task
        play_task = asyncio.create_task(_play(buf.strip()))

    if play_task:
        await play_task

    full = re.sub(r"^(Bender|Alisa|Assistant)\s*:\s*", "", full, flags=re.I).strip()
    _MEMORY.append({"role": "assistant", "content": full})
    if len(_MEMORY) > _MAX_MEM:
        _MEMORY.pop(0)

    logger.info("turn_done", total_ms=int((time.monotonic() - t0) * 1000))


# ── Button trigger ────────────────────────────────────────────────────────────

def _drain_stdin():
    """Stdin bufferida qolgan barcha ma'lumotni tozalash."""
    try:
        while select.select([sys.stdin], [], [], 0.0)[0]:
            os.read(sys.stdin.fileno(), 4096)
    except Exception:
        pass


async def _keyboard_trigger():
    """Enter bosing → trigger. 'q' + Enter → chiqish."""
    print("\n  ╔══════════════════════════════════╗")
    print("  ║  Enter → gapiring                ║")
    print("  ║  q + Enter → chiqish             ║")
    print("  ╚══════════════════════════════════╝\n")

    while True:
        # Oldingi interaksiyadan qolgan bufferni tozalash
        _drain_stdin()
        try:
            line = await asyncio.to_thread(input, "  [Enter] > ")
        except (EOFError, KeyboardInterrupt):
            break
        stripped = line.strip().lower()
        if stripped in ("q", "quit", "exit", "chiq"):
            print("Chiqilmoqda...")
            break
        yield  # har qanday Enter trigger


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

    print(f"  Gemini model : {_gemini_model}")
    print(f"  TTS ovoz     : {_TTS_VOICES['uz'][0]}")
    print(f"  Mic          : {_ALSA_INPUT}")
    print(f"  Speaker      : {_ALSA_OUTPUT}")

    async for _ in _keyboard_trigger():
        print("  ● Tinglayapman...", end=" ", flush=True)
        _play_beep()

        t_rec = time.monotonic()
        audio = await asyncio.to_thread(record_until_silence)

        if not audio:
            print(" (nutq aniqlanmadi)\n")
            continue

        rec_ms = int((time.monotonic() - t_rec) * 1000)
        print(f" ({rec_ms}ms) → STT...", end="", flush=True)

        try:
            text = await stt(audio)
        except Exception as e:
            print(f" STT xato: {e}\n")
            continue

        if not text:
            print(" (bo'sh)\n")
            continue

        print(f"\n  Siz: {text}")
        print("  Bender: ", end="", flush=True)

        await respond(text)
        print()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nTo'xtatildi.")
