"""Speech-to-Text — Gemini Cloud STT (asosiy) + faster-whisper (zahira).

STT zanjiri:
  1. Gemini API  — eng aniq, uz/ru/en avtomatik, internet kerak
  2. faster-whisper (small/medium) — lokal, internet kerak emas
  3. whisper.cpp  — eng minimal zahira
"""

import base64
import io
import os
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Optional

import numpy as np
import structlog

from alisa.core.config import get_config
from alisa.voice.dialect_normalizer import post_process_stt, get_initial_prompt_for_uzbek

logger = structlog.get_logger()

# Try to import faster-whisper
try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    FASTER_WHISPER_AVAILABLE = False
    logger.info("faster_whisper_not_available", fallback="whisper.cpp")

# Global model instance (stays loaded in memory)
_whisper_model: Optional[object] = None


def _get_whisper_model():
    """Get or initialize the faster-whisper model (singleton).
    
    Supports both standard models ('small', 'medium') and 
    HuggingFace model IDs ('BlueRaccoon/whisper-small-uz').
    """
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model

    cfg = get_config().get("stt", {})
    model_id = cfg.get("model", "tiny")
    device = cfg.get("device", "cpu")
    compute_type = cfg.get("compute_type", "int8")

    logger.info("loading_whisper_model", model=model_id, device=device, compute_type=compute_type)

    try:
        _whisper_model = WhisperModel(
            model_id,
            device=device,
            compute_type=compute_type,
            cpu_threads=cfg.get("cpu_threads", 4),
        )
        logger.info("whisper_model_loaded", model=model_id)
    except Exception as e:
        logger.error("whisper_model_load_failed", model=model_id, error=str(e))
        if model_id != "small":
            logger.info("whisper_fallback_to_small")
            _whisper_model = WhisperModel(
                "small",
                device=device,
                compute_type=compute_type,
                cpu_threads=cfg.get("cpu_threads", 4),
            )
            logger.info("whisper_model_loaded", model="small")

    return _whisper_model


def _normalize_audio(wav_bytes: bytes, target_rms: float = 3000.0) -> bytes:
    """Audio ovozini maqsad RMS ga kuchaytirish (past signal muammosini hal qiladi)."""
    try:
        buf = io.BytesIO(wav_bytes)
        with wave.open(buf) as wf:
            params = wf.getparams()
            raw = wf.readframes(wf.getnframes())

        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        rms = np.sqrt(np.mean(data ** 2))

        if rms < 50:  # Deyarli jim — kuchaytirmasdan qaytaramiz
            return wav_bytes

        if rms >= target_rms * 0.8:  # faqat yetarli signal bo'lsa o'tkazadi
            return wav_bytes

        # Kuchaytirish koeffitsienti (WebRTC dan keyin ko'p kuchaytirish shart emas)
        factor = min(target_rms / (rms + 1e-6), 10.0)  # maksimum 10x (avval 20x edi)
        boosted = np.clip(data * factor, -32767, 32767).astype(np.int16)

        logger.info("audio_normalized", rms_before=f"{rms:.0f}",
                    rms_after=f"{np.sqrt(np.mean(boosted.astype(np.float32)**2)):.0f}",
                    factor=f"{factor:.1f}x")

        out = io.BytesIO()
        with wave.open(out, 'wb') as wf:
            wf.setparams(params)
            wf.writeframes(boosted.tobytes())
        return out.getvalue()
    except Exception:
        return wav_bytes


def _transcribe_gemini(wav_bytes: bytes) -> str:
    """Gemini API orqali STT — uz/ru/en avtomatik, eng aniq."""
    try:
        import httpx
        cfg = get_config()
        api_key = next(
            (p.get("api_key", "") for p in cfg.get("llm", {}).get("providers", [])
             if p.get("name") == "gemini"),
            ""
        )
        if not api_key:
            return ""

        audio_b64 = base64.b64encode(wav_bytes).decode()
        payload = {
            "contents": [{
                "parts": [
                    {"text": (
                        "Ushbu audio yozuvdagi nutqni aniq matn shaklida yozing. "
                        "Faqat gaplarni qaytaring, hech qanday izoh yoki qo'shimcha yozmang. "
                        "Til o'zbek, rus yoki ingliz bo'lishi mumkin. "
                        "Rus tilida bo'lsa, kirill alifbosida yozing."
                    )},
                    {"inlineData": {"mimeType": "audio/wav", "data": audio_b64}}
                ]
            }],
            "generationConfig": {"temperature": 0}
        }
        model = next(
            (p.get("model", "gemini-2.5-flash") for p in cfg.get("llm", {}).get("providers", [])
             if p.get("name") == "gemini"),
            "gemini-2.5-flash"
        )
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
            json=payload, timeout=10  # 10s — Gemini STT uchun
        )
        if resp.status_code != 200:
            return ""
        data = resp.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        if not parts:
            return ""
        text = parts[0].get("text", "").strip()
        logger.info("stt_done", method="gemini", text_len=len(text))
        return text
    except Exception as e:
        logger.warning("gemini_stt_failed", error=str(e))
        return ""


def transcribe(wav_bytes: bytes, wake_word_mode: bool = False) -> str:
    """Transcribe WAV audio bytes to text.

    wake_word_mode=True: VAD o'chirilgan, sezgirroq (qisqa so'zlar uchun)
    """
    if not wav_bytes:
        return ""

    wav_bytes = _normalize_audio(wav_bytes)

    cfg = get_config().get("stt", {})
    engine = cfg.get("engine", "auto")

    # Wake word rejimida — faqat lokal (tez kerak, 0.3s target)
    if wake_word_mode:
        if FASTER_WHISPER_AVAILABLE:
            return post_process_stt(_transcribe_faster_whisper(wav_bytes, wake_word_mode=True))
        return post_process_stt(_transcribe_whisper_cpp(wav_bytes))

    # engine="gemini" — Gemini asosiy, Whisper zahira
    _no_speech = {"nutq mavjud emas", "nutq aniqlanmadi", "no speech", "qo'ng'iroq", "jiringlash"}
    if engine == "gemini":
        result = _transcribe_gemini(wav_bytes)
        if result and not any(p in result.lower() for p in _no_speech):
            return post_process_stt(result)
        # Gemini timeout/xato yoki nutq yo'q → Whisper zahira
        logger.info("gemini_stt_fallback_to_whisper")
        if FASTER_WHISPER_AVAILABLE:
            return post_process_stt(_transcribe_faster_whisper(wav_bytes))
        return ""

    # engine="whisper" — faqat lokal
    if engine == "whisper":
        if FASTER_WHISPER_AVAILABLE:
            return post_process_stt(_transcribe_faster_whisper(wav_bytes))
        return post_process_stt(_transcribe_whisper_cpp(wav_bytes))

    # engine="auto": Gemini + Whisper parallel, eng yaxshi natija
    if FASTER_WHISPER_AVAILABLE:
        import concurrent.futures

        _skip = {"audio yozuvda nutq mavjud emas", "nutq aniqlanmadi",
                 "no speech detected", "audio does not contain speech"}

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            gfut = pool.submit(_transcribe_gemini, wav_bytes)
            wfut = pool.submit(_transcribe_faster_whisper, wav_bytes)

            gemini_raw  = gfut.result(timeout=6)
            whisper_raw = wfut.result(timeout=15)

        gemini_clean  = post_process_stt(gemini_raw)  if gemini_raw  else ""
        whisper_clean = post_process_stt(whisper_raw) if whisper_raw else ""

        # "nutq yo'q" xabarlarini o'chirib tashlash
        if any(p in gemini_clean.lower() for p in _skip):
            gemini_clean = ""

        g_words = len(gemini_clean.split()) if gemini_clean else 0
        w_words = len(whisper_clean.split()) if whisper_clean else 0

        # Har ikkalasi ham 0 → bo'sh
        if not g_words and not w_words:
            return ""

        # Ko'proq so'z qaytarganini tanlaymiz
        # (1 so'z Gemini vs 3 so'z Whisper → Whisper yaxshiroq)
        if g_words >= w_words and g_words > 0:
            logger.info("stt_winner", winner="gemini", g=g_words, w=w_words,
                        text=gemini_clean[:40])
            return gemini_clean
        else:
            logger.info("stt_winner", winner="whisper", g=g_words, w=w_words,
                        text=whisper_clean[:40])
            return whisper_clean

    return post_process_stt(_transcribe_whisper_cpp(wav_bytes))


def _transcribe_faster_whisper(wav_bytes: bytes, wake_word_mode: bool = False) -> str:
    """Transcribe using faster-whisper with Uzbek fine-tuned model."""
    cfg = get_config().get("stt", {})
    # language=None o'zbek bo'lmagan tilni topishi mumkin.
    # Config da belgilangan bo'lsa shu, aks holda "uz" majburlash.
    language = cfg.get("language") or "uz"

    temp_dir = "/dev/shm" if os.path.exists("/dev/shm") else None
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=temp_dir)
    try:
        tmp.write(wav_bytes)
        tmp.close()

        model = _get_whisper_model()

        if wake_word_mode:
            # Wake word: language=None (auto) — "bender" barcha tilda bir xil
            segments, info = model.transcribe(
                tmp.name,
                language=None,
                beam_size=1,
                best_of=1,
                temperature=0.0,
                no_speech_threshold=0.8,
                vad_filter=False,
            )
            logger.debug("wake_lang", lang=info.language, prob=f"{info.language_probability:.2f}")
        else:
            segments, info = model.transcribe(
                tmp.name,
                language=language,
                beam_size=cfg.get("beam_size", 1),
                best_of=cfg.get("best_of", 1),
                temperature=0.0,
                initial_prompt=cfg.get("initial_prompt", None) or None,
                vad_filter=False,
                condition_on_previous_text=False,
                no_speech_threshold=cfg.get("no_speech_threshold", 0.7),
                max_initial_timestamp=10.0,     # cheksiz hallusinatsiyani to'xtatish
            )

        raw_segs = [seg.text.strip() for seg in segments if seg.text.strip()]
        # Takrorlanuvchi segmentlarni olib tashlash (hallusinatsiya)
        seen, unique = set(), []
        for s in raw_segs:
            key = s.lower().strip(".,!? ")
            if key not in seen:
                seen.add(key)
                unique.append(s)
        text = " ".join(unique).strip()
        # Whisper ichida takrorlanuvchi so'z guruhlari (hallusinatsiya)
        # "saat nechida? saat nechida?" → "saat nechida?"
        words = text.split()
        half = len(words) // 2
        if half > 1 and words[:half] == words[half:]:
            text = " ".join(words[:half])
        logger.info("stt_done", text_len=len(text), language=info.language,
                   probability=f"{info.language_probability:.2f}", method="faster_whisper")
        return text

    except Exception as e:
        logger.error("faster_whisper_error", error=str(e))
        return _transcribe_whisper_cpp(wav_bytes)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _transcribe_whisper_cpp(wav_bytes: bytes) -> str:
    """Transcribe using whisper.cpp subprocess (fallback)."""
    cfg = get_config().get("whisper", {})
    binary = cfg.get("binary", "/usr/local/bin/whisper-cli")
    model = cfg.get("model", "/opt/alisa/models/ggml-base.bin")
    language = cfg.get("language", "uz")

    temp_dir = "/dev/shm" if os.path.exists("/dev/shm") else None
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=temp_dir)
    try:
        tmp.write(wav_bytes)
        tmp.close()

        cmd = [binary, "-m", model, "-l", language, "-f", tmp.name, "--no-timestamps"]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

        if result.returncode != 0:
            logger.error("whisper_cpp_failed", stderr=result.stderr[:200])
            return ""

        text = result.stdout.strip()
        logger.info("stt_done", text_len=len(text), method="whisper_cpp")
        return text

    except subprocess.TimeoutExpired:
        logger.error("whisper_cpp_timeout")
        return ""
    except FileNotFoundError:
        logger.error("whisper_binary_not_found", binary=binary)
        return ""
    except Exception as e:
        logger.error("stt_error", error=str(e))
        return ""
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def unload_model():
    """Unload the whisper model to free memory."""
    global _whisper_model
    if _whisper_model is not None:
        del _whisper_model
        _whisper_model = None
        logger.info("whisper_model_unloaded")
