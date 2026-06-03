"""Audio I/O — ALSA (USB) va PipeWire (Bluetooth) + WebRTC preprocessing.

Qurilma prefikslari:
  "plughw:X,Y"  — ALSA to'g'ridan-to'g'ri (USB mic/speaker)
  "pw:NODE"     — PipeWire node (Bluetooth speaker/mic)
  "default"     — tizim default qurilmasi

WebRTC preprocessing (linux-voice-assistant dan olingan):
  - AGC (Automatic Gain Control) — past ovozni avtomatik kuchaytiradi
  - Noise Suppression — fon shovqinini filtrlab tashlaydi
  - 10ms framelarda ishlaydi (160 samples × 2 bytes = 320 bytes/frame)

Config (config.yaml):
  audio:
    input_device:  auto
    output_device: auto
    webrtc_agc:   2   # AGC darajasi 0-3 (0=o'chirilgan, 3=maksimal)
    webrtc_ns:    2   # Noise Suppression 0-3
"""

import asyncio
import io
import re
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Optional

import numpy as np
import structlog

from alisa.core.config import get_config

# ─── WebRTC Audio Processor (linux-voice-assistant dan ilhomlangan) ───────────

try:
    from webrtc_noise_gain import AudioProcessor as _WebRTCAP
    _WEBRTC_OK = True
except ImportError:
    _WEBRTC_OK = False


class WebRTCProcessor:
    """AGC + Noise Suppression — 10ms framelarda ishlaydi.

    agc_level : 0-3  (0=off, 3=maksimal kuchaytirish)
    ns_level  : 0-3  (0=off, 3=maksimal tozalash)
    """
    FRAME_BYTES = 320   # 160 samples × 2 byte (16kHz, 16-bit mono, 10ms)

    def __init__(self, agc_level: int = 2, ns_level: int = 2):
        if not _WEBRTC_OK:
            self._apm = None
            return
        self._apm = _WebRTCAP(agc_level, ns_level)
        self._buf = bytearray()

    @property
    def available(self) -> bool:
        return self._apm is not None

    def reset(self):
        """Buffer ni tozalash — har yangi yozuvdan oldin chaqirilsin."""
        self._buf.clear()

    def process(self, raw_bytes: bytes) -> bytes:
        """Raw PCM bytes → WebRTC processed bytes (streaming uchun)."""
        if not self._apm:
            return raw_bytes
        self._buf.extend(raw_bytes)
        out = []
        while len(self._buf) >= self.FRAME_BYTES:
            frame = bytes(self._buf[:self.FRAME_BYTES])
            del self._buf[:self.FRAME_BYTES]
            result = self._apm.Process10ms(frame)
            out.append(result.audio)
        return b"".join(out)

    def process_wav(self, wav_bytes: bytes) -> bytes:
        """To'liq WAV → WebRTC → WAV (buffer har safar reset qilinadi)."""
        if not self._apm:
            return wav_bytes
        try:
            self.reset()  # har safar toza boshlaymiz
            buf = io.BytesIO(wav_bytes)
            with wave.open(buf) as wf:
                params = wf.getparams()
                raw = wf.readframes(wf.getnframes())
            processed = self.process(raw)
            self.reset()  # qolgan byteslarni ham tozalaymiz
            out = io.BytesIO()
            with wave.open(out, 'wb') as wf2:
                wf2.setparams(params)
                wf2.writeframes(processed)
            return out.getvalue()
        except Exception:
            return wav_bytes


def _make_webrtc() -> WebRTCProcessor:
    cfg = get_config().get("audio", {})
    agc = int(cfg.get("webrtc_agc", 2))
    ns  = int(cfg.get("webrtc_ns",  2))
    p = WebRTCProcessor(agc, ns)
    if p.available:
        logger.info("webrtc_processor_ready", agc=agc, ns=ns)
    else:
        logger.warning("webrtc_not_available", hint="pip install webrtc-noise-gain")
    return p

logger = structlog.get_logger()

SAMPLE_RATE = 16000
CHANNELS    = 1

# Startup da WebRTC processor yaratamiz
_webrtc: Optional[WebRTCProcessor] = None

def _get_webrtc() -> WebRTCProcessor:
    global _webrtc
    if _webrtc is None:
        _webrtc = _make_webrtc()
    return _webrtc


# ─── PipeWire qurilma topish ──────────────────────────────────────────────────

def _find_bt_sink() -> str:
    """Bluetooth speaker node nomini wpctl orqali topish."""
    try:
        r = subprocess.run(["wpctl", "status"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.splitlines():
            m = re.search(r"bluez_output\.[^\s]+", line)
            if m:
                return m.group(0)
    except Exception:
        pass
    return ""


def _find_bt_source() -> str:
    """Bluetooth mic node nomini wpctl orqali topish (internal capture emas)."""
    try:
        r = subprocess.run(["wpctl", "status"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.splitlines():
            if "capture_internal" in line:
                continue
            m = re.search(r"bluez_input\.[^\s]+", line)
            if m:
                return m.group(0)
    except Exception:
        pass
    return ""


def _find_usb_mic() -> str:
    """USB mic ALSA qurilma nomini topish (UAC/USB Audio)."""
    try:
        r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.lower().splitlines():
            if "card" in line and any(x in line for x in ["uac", "usb audio", "usbaudio"]):
                m = re.search(r"card (\d+):", line)
                if m:
                    dev = f"plughw:{m.group(1)},0"
                    logger.info("usb_mic_found", device=dev)
                    return dev
    except Exception:
        pass
    return ""


def _find_usb_speaker() -> str:
    """USB speaker ALSA qurilma nomini topish."""
    try:
        r = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.lower().splitlines():
            if "card" in line and any(x in line for x in ["usb audio device", "usbaudio"]):
                m = re.search(r"card (\d+):", line)
                if m:
                    return f"plughw:{m.group(1)},0"
    except Exception:
        pass
    return ""


# ─── Qurilma aniqlash ─────────────────────────────────────────────────────────

def _detect_output_device() -> str:
    cfg = get_config().get("audio", {})

    # Eski "output_device_name" maydoni (orqaga muvofiqlik)
    override = cfg.get("output_device_name", "")
    if override:
        return override

    pref = cfg.get("output_device", "auto")

    if pref not in ("auto", "bluetooth", "usb"):
        return pref  # foydalanuvchi to'g'ridan-to'g'ri belgilagan

    if pref == "usb":
        spk = _find_usb_speaker()
        return spk if spk else "default"

    if pref == "bluetooth":
        bt = _find_bt_sink()
        return f"pw:{bt}" if bt else "default"

    # auto: Bluetooth > USB > pulse (PipeWire default)
    bt = _find_bt_sink()
    if bt:
        logger.info("bt_speaker_found", node=bt)
        return f"pw:{bt}"
    spk = _find_usb_speaker()
    if spk:
        logger.info("usb_speaker_found", device=spk)
        return spk
    # "pulse" — aplay -D pulse PipeWire orqali default sink ga yo'naltiradi (BT speaker)
    return "pulse"


def _detect_input_device() -> str:
    cfg = get_config().get("audio", {})

    override = cfg.get("input_device_name", "")
    if override:
        return override

    pref = cfg.get("input_device", "auto")

    if pref not in ("auto", "usb", "bluetooth"):
        return pref

    if pref == "usb":
        mic = _find_usb_mic()
        return mic if mic else "default"

    if pref == "bluetooth":
        bt = _find_bt_source()
        return f"pw:{bt}" if bt else "default"

    # auto: USB > Bluetooth > default
    mic = _find_usb_mic()
    if mic:
        return mic
    bt = _find_bt_source()
    if bt:
        logger.info("bt_mic_found", node=bt)
        return f"pw:{bt}"
    return "default"


# Startup da bir marta aniqlaymiz
ALSA_OUTPUT: str = _detect_output_device()
ALSA_INPUT:  str = _detect_input_device()

logger.info("audio_devices_ready",
            input=ALSA_INPUT,
            output=ALSA_OUTPUT)


# ─── Qurilma turini tekshirish ────────────────────────────────────────────────

def _is_pipewire(device: str) -> bool:
    return device.startswith("pw:")


def _pw_node(device: str) -> str:
    """'pw:node_name' dan node nomini olish."""
    return device[3:]


# ─── Buyruqlar ────────────────────────────────────────────────────────────────

def _arecord_cmd(device: str, sample_rate: int, channels: int,
                 duration_sec: Optional[float] = None,
                 output_path: Optional[str] = None) -> list:
    """arecord yoki pw-record buyruq ro'yxatini yaratish."""
    if _is_pipewire(device):
        cmd = [
            "pw-record",
            "--format", "s16",
            "--rate",   str(sample_rate),
            "--channels", str(channels),
            "--target", _pw_node(device),
        ]
        if duration_sec is not None:
            cmd += ["--stop-on-empty", str(int(duration_sec * 1000))]
            # pw-record uchun duration boshqacha; faylga yozamiz
        cmd.append(output_path if output_path else "-")
    else:
        cmd = [
            "arecord", "-D", device,
            "-f", "S16_LE",
            "-r", str(sample_rate),
            "-c", str(channels),
        ]
        if duration_sec is not None:
            cmd += ["-d", str(int(duration_sec))]
        cmd.append(output_path if output_path else "-")
        if output_path is None:
            cmd.insert(cmd.index("-"), "-q")
    return cmd


def _aplay_cmd(device: str, wav_path: str) -> list:
    """aplay yoki pw-play buyruq ro'yxatini yaratish."""
    if _is_pipewire(device):
        return ["pw-play", "--target", _pw_node(device), wav_path]
    return ["aplay", "-D", device, wav_path]


# ─── Sox noise reduction ──────────────────────────────────────────────────────

_NOISE_PROF    = Path(__file__).parent.parent.parent / "noise.prof"
_SOX_LEVEL     = 0.28


def _apply_noise_reduction(wav_path: str) -> str:
    if not _NOISE_PROF.exists():
        return wav_path
    out = wav_path.replace(".wav", "_nr.wav")
    try:
        r = subprocess.run(
            ["sox", wav_path, out, "noisered", str(_NOISE_PROF), str(_SOX_LEVEL)],
            capture_output=True, timeout=5,
        )
        if r.returncode == 0 and Path(out).exists() and Path(out).stat().st_size > 100:
            Path(wav_path).unlink(missing_ok=True)
            return out
    except Exception:
        pass
    return wav_path


def calibrate_noise(duration_sec: float = 2.0) -> bool:
    """Fon shovqin profilini yaratish."""
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm")
    tmp_path = tmp.name
    tmp.close()

    device = ALSA_INPUT
    try:
        if _is_pipewire(device):
            cmd = ["pw-record", "--format", "s16", "--rate", "16000",
                   "--channels", "1", "--target", _pw_node(device), tmp_path]
        else:
            cmd = ["arecord", "-D", device, "-f", "S16_LE",
                   "-r", "16000", "-c", "1", "-d", str(int(duration_sec)), tmp_path]

        r = subprocess.run(cmd, capture_output=True, timeout=duration_sec + 10)
        if r.returncode != 0:
            return False

        prof = subprocess.run(
            ["sox", tmp_path, "-n", "noiseprof", str(_NOISE_PROF)],
            capture_output=True, timeout=5,
        )
        logger.info("noise_profile_created", path=str(_NOISE_PROF))
        return prof.returncode == 0
    except Exception as e:
        logger.warning("noise_calibration_failed", error=str(e))
        return False
    finally:
        Path(tmp_path).unlink(missing_ok=True)


# ─── Asosiy funksiyalar ───────────────────────────────────────────────────────

def _get_audio_params():
    cfg = get_config().get("audio", {})
    return cfg.get("sample_rate", SAMPLE_RATE), cfg.get("channels", CHANNELS)


def record_audio(duration_sec: float = 5.0, denoise: bool = True) -> bytes:
    """Mikrofondan audio yozib olish, WAV bytes qaytarish."""
    sample_rate, channels = _get_audio_params()
    device = ALSA_INPUT

    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm")
    tmp_path = tmp.name
    tmp.close()

    try:
        if _is_pipewire(device):
            cmd = ["pw-record",
                   "--format", "s16", "--rate", str(sample_rate),
                   "--channels", str(channels),
                   "--target", _pw_node(device),
                   tmp_path]
            # pw-record duration uchun timeout ishlatamiz
            r = subprocess.run(cmd, capture_output=True, timeout=duration_sec + 10)
        else:
            r = subprocess.run(
                ["arecord", "-D", device, "-f", "S16_LE",
                 "-r", str(sample_rate), "-c", str(channels),
                 "-d", str(int(duration_sec)), tmp_path],
                capture_output=True, timeout=duration_sec + 5,
            )

        if r.returncode != 0:
            logger.error("record_failed", stderr=r.stderr[:100].decode(errors="ignore"))
            return b""

        # WebRTC preprocessing
        webrtc = _get_webrtc()
        if webrtc.available:
            with open(tmp_path, "rb") as f:
                raw = f.read()
            processed = webrtc.process_wav(raw)
            with open(tmp_path, "wb") as f:
                f.write(processed)

        if denoise:
            tmp_path = _apply_noise_reduction(tmp_path)

        with open(tmp_path, "rb") as f:
            return f.read()

    except subprocess.TimeoutExpired:
        logger.error("record_timeout")
        return b""
    except Exception as e:
        logger.error("record_failed", error=str(e))
        return b""
    finally:
        Path(tmp_path).unlink(missing_ok=True)


# Joriy aplay/pw-play jarayoni — barge-in uchun
_current_play_proc: Optional[subprocess.Popen] = None
_play_lock = threading.Lock()


def play_audio(wav_path: str) -> None:
    """WAV faylni speaker orqali ijro etish."""
    global _current_play_proc
    device = ALSA_OUTPUT
    cmd = _aplay_cmd(device, wav_path)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with _play_lock:
            _current_play_proc = proc
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        logger.error("play_timeout", path=wav_path)
    except FileNotFoundError:
        logger.error("play_command_not_found", cmd=cmd[0])
    except Exception as e:
        logger.error("play_failed", error=str(e))
    finally:
        with _play_lock:
            _current_play_proc = None


def stop_playing() -> None:
    """Joriy ovozni to'xtatish (barge-in)."""
    global _current_play_proc
    with _play_lock:
        proc = _current_play_proc
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            proc.kill()
        logger.info("playback_interrupted")


def record_until_silence(
    max_sec: float = 8.0,
    silence_ms: int = 700,
    start_timeout_sec: float = 2.0,
    energy_threshold_rms: float = 0.01,
) -> bytes:
    """Ovoz to'xtaguncha yozib olish — ALSA va PipeWire ikkisini qo'llab-quvvatlaydi."""
    sample_rate, channels = _get_audio_params()
    device = ALSA_INPUT

    chunk_ms       = 80
    chunk_samples  = int(sample_rate * chunk_ms / 1000)
    chunk_bytes    = chunk_samples * channels * 2  # 16-bit

    silence_chunks_needed  = silence_ms // chunk_ms
    start_timeout_chunks   = int(start_timeout_sec * 1000 / chunk_ms)
    max_chunks             = int(max_sec * 1000 / chunk_ms)
    threshold_raw          = energy_threshold_rms * 32768.0

    # Buyruqni qurilma turiga qarab tanlash
    if _is_pipewire(device):
        cmd = [
            "pw-record",
            "--format", "s16",
            "--rate",   str(sample_rate),
            "--channels", str(channels),
            "--target", _pw_node(device),
            "-",  # stdout ga raw PCM
        ]
    else:
        cmd = [
            "arecord", "-D", device,
            "-f", "S16_LE",
            "-r", str(sample_rate),
            "-c", str(channels),
            "-q",
            "-",  # stdout ga raw PCM
        ]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    webrtc = _get_webrtc()
    webrtc.reset()  # oldingi yozuvdan qolgan byteslarni tozalash
    frames         = []
    silence_count  = 0
    speech_started = False
    chunks_done    = 0

    try:
        while chunks_done < max_chunks:
            chunk = proc.stdout.read(chunk_bytes)
            if not chunk or len(chunk) < chunk_bytes:
                break
            chunks_done += 1

            # WebRTC AGC + Noise Suppression (real-time, 10ms frames)
            if webrtc.available:
                chunk = webrtc.process(chunk) or chunk

            samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
            rms = np.sqrt(np.mean(samples ** 2))

            if not speech_started:
                if rms > threshold_raw:
                    speech_started = True
                    frames.append(chunk)
                    silence_count = 0
                    logger.info("speech_started", rms=f"{rms:.0f}")
                elif chunks_done > start_timeout_chunks:
                    logger.debug("speech_start_timeout")
                    break
            else:
                frames.append(chunk)
                if rms <= threshold_raw:
                    silence_count += 1
                    if silence_count >= silence_chunks_needed:
                        logger.info("silence_detected", ms=silence_count * chunk_ms)
                        break
                else:
                    silence_count = 0

    except Exception as e:
        logger.error("record_until_silence_error", error=str(e))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    if not frames:
        logger.debug("no_speech_captured")
        return b""

    raw = b"".join(frames)

    # Software gain: signal kuchsiz bo'lsa kuchaytirish (USB mic uchun)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    rms = np.sqrt(np.mean(samples ** 2))
    if 0 < rms < 2000:  # target 4000 raw (~0.12 normalized)
        gain = min(4000.0 / (rms + 1e-6), 30.0)  # max 30x
        samples = np.clip(samples * gain, -32767, 32767)
        raw = samples.astype(np.int16).tobytes()
        logger.info("audio_gain_applied", rms_before=f"{rms:.0f}", gain=f"{gain:.1f}x")

    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm")
    tmp_path = tmp.name
    tmp.close()

    with wave.open(tmp_path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw)

    tmp_path = _apply_noise_reduction(tmp_path)

    duration = len(frames) * chunk_ms / 1000
    logger.info("recording_complete",
                duration_sec=f"{duration:.1f}",
                device=device[:30])

    with open(tmp_path, "rb") as f:
        data = f.read()
    Path(tmp_path).unlink(missing_ok=True)
    return data


# ─── Async wrappers ───────────────────────────────────────────────────────────

async def async_record_audio(duration_sec: float = 5.0) -> bytes:
    return await asyncio.to_thread(record_audio, duration_sec)


async def async_play_audio(wav_path: str) -> None:
    await asyncio.to_thread(play_audio, wav_path)


async def async_stop_playing() -> None:
    await asyncio.to_thread(stop_playing)


async def async_record_until_silence(
    max_sec: float = 8.0,
    silence_ms: int = 700,
    start_timeout_sec: float = 2.0,
    energy_threshold_rms: float = 0.01,
) -> bytes:
    return await asyncio.to_thread(
        record_until_silence, max_sec, silence_ms, start_timeout_sec, energy_threshold_rms
    )


# ─── Diagnostika ─────────────────────────────────────────────────────────────

def test_audio_devices() -> dict:
    """Audio qurilmalarni tekshirish."""
    import shutil
    result = {
        "input":  ALSA_INPUT,
        "output": ALSA_OUTPUT,
        "input_type":  "pipewire" if _is_pipewire(ALSA_INPUT)  else "alsa",
        "output_type": "pipewire" if _is_pipewire(ALSA_OUTPUT) else "alsa",
        "arecord": bool(shutil.which("arecord")),
        "aplay":   bool(shutil.which("aplay")),
        "pw_record": bool(shutil.which("pw-record")),
        "pw_play":   bool(shutil.which("pw-play")),
    }
    # Input test
    try:
        if _is_pipewire(ALSA_INPUT):
            r = subprocess.run(
                ["pw-record", "--format", "s16", "--rate", "16000",
                 "--channels", "1", "--target", _pw_node(ALSA_INPUT), "/dev/null"],
                capture_output=True, timeout=3
            )
        else:
            r = subprocess.run(
                ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE",
                 "-r", "16000", "-c", "1", "-d", "1", "/dev/null"],
                capture_output=True, timeout=3
            )
        result["input_ok"] = r.returncode == 0
    except Exception:
        result["input_ok"] = False

    result["output_ok"] = (
        bool(shutil.which("pw-play")) if _is_pipewire(ALSA_OUTPUT)
        else bool(shutil.which("aplay"))
    )
    return result


def reload_devices() -> None:
    """Qurilmalarni qayta aniqlash (config o'zgarganda)."""
    global ALSA_INPUT, ALSA_OUTPUT
    ALSA_INPUT  = _detect_input_device()
    ALSA_OUTPUT = _detect_output_device()
    logger.info("audio_devices_reloaded", input=ALSA_INPUT, output=ALSA_OUTPUT)
