"""Wake word detection — Porcupine (birlamchi) → openWakeWord → energy+STT.

Ustuvorlik:
  1. Porcupine + custom "Alisa" model  — eng aniq, real-time, < 5% CPU
  2. openWakeWord custom model         — bepul, ONNX, agar .onnx fayl bo'lsa
  3. energy+STT (Whisper)              — zahira, sekin

Config (config.yaml):
  wake_word:
    porcupine_key: "your_access_key"
    porcupine_model: "/home/baxrom/alisa_ai/wake_models/Alisa_RPi.ppn"
    oww_model: "/home/baxrom/alisa_ai/wake_models/alisa.onnx"
"""

import asyncio
import subprocess
import time
from pathlib import Path

import numpy as np
import structlog

from alisa.core.config import get_config
from alisa.voice.audio_io import ALSA_INPUT

logger = structlog.get_logger()

# --- Porcupine ---
try:
    import pvporcupine
    _PORCUPINE_AVAILABLE = True
except ImportError:
    _PORCUPINE_AVAILABLE = False

# --- openWakeWord ---
try:
    from openwakeword.model import Model as OWWModel
    _OWW_AVAILABLE = True
except ImportError:
    _OWW_AVAILABLE = False

CHUNK_SAMPLES = 512   # Porcupine frame size


class WakeWordDetector:
    """Multi-engine wake word detector.

    Porcupine → OWW custom → energy+STT
    """

    def __init__(self):
        cfg = get_config().get("wake_word", {})
        self.keyword  = cfg.get("keyword", "alisa").lower()
        self.keywords = [k.lower() for k in cfg.get("keywords", [self.keyword])]
        self.cooldown = cfg.get("confirmation_cooldown_sec", 0.5)
        energy_cfg    = cfg.get("energy_gated", {})
        self.energy_threshold = energy_cfg.get("threshold", 650)

        self.is_listening  = False
        self._last_trigger = 0.0

        # Porcupine sozlamalari
        self._porcupine_key   = cfg.get("porcupine_key", "")
        self._porcupine_model = cfg.get("porcupine_model", "")

        # OWW custom model
        self._oww_model_path = cfg.get("oww_model", "")

        # Local SVM model
        self._local_model_path = str(
            Path(__file__).parent.parent.parent / "wake_models" / "bender_local.pkl"
        )

        self._method = self._detect_best_method()
        logger.info("wake_detector_init", method=self._method, keyword=self.keyword)

    def _detect_best_method(self) -> str:
        cfg = get_config().get("wake_word", {})
        if cfg.get("method") == "energy_stt":
            return "energy_stt"
        if (_PORCUPINE_AVAILABLE and self._porcupine_key
                and Path(self._porcupine_model).exists()):
            return "porcupine"
        if _OWW_AVAILABLE and Path(self._oww_model_path).exists():
            return "oww_custom"
        if Path(self._local_model_path).exists():
            return "local_svm"
        return "energy_stt"

    # ------------------------------------------------------------------ #

    async def start_listening(self, callback):
        self.is_listening = True
        logger.info("wake_listening", method=self._method, keyword=self.keyword)

        if self._method == "porcupine":
            await self._listen_porcupine(callback)
        elif self._method == "oww_custom":
            await self._listen_oww_custom(callback)
        elif self._method == "local_svm":
            await self._listen_local_svm(callback)
        else:
            await self._listen_energy_stt(callback)

    def stop_listening(self):
        self.is_listening = False

    # ------------------------------------------------------------------ #
    #  1. Porcupine (eng tez va aniq)                                      #
    # ------------------------------------------------------------------ #

    async def _listen_porcupine(self, callback):
        """Porcupine custom model bilan real-time detection (~512 sample/~32ms)."""
        try:
            porcupine = pvporcupine.create(
                access_key=self._porcupine_key,
                keyword_paths=[self._porcupine_model],
                sensitivities=[0.5],
            )
            logger.info("porcupine_loaded", frame_length=porcupine.frame_length,
                        sample_rate=porcupine.sample_rate)
        except Exception as e:
            logger.error("porcupine_init_failed", error=str(e))
            await self._listen_energy_stt(callback)
            return

        proc = subprocess.Popen(
            ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE",
             "-r", str(porcupine.sample_rate), "-c", "1", "-q", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        frame_bytes = porcupine.frame_length * 2  # int16

        try:
            while self.is_listening:
                raw = await asyncio.to_thread(proc.stdout.read, frame_bytes)
                if not raw or len(raw) < frame_bytes:
                    await asyncio.sleep(0.01)
                    continue

                pcm = np.frombuffer(raw, dtype=np.int16).tolist()
                result = await asyncio.to_thread(porcupine.process, pcm)

                if result >= 0:
                    now = time.time()
                    if now - self._last_trigger > self.cooldown:
                        self._last_trigger = now
                        logger.info("wake_word_detected",
                                    keyword=self.keyword, method="porcupine")
                        await callback()

        except Exception as e:
            logger.error("porcupine_listen_error", error=str(e))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
            porcupine.delete()

    # ------------------------------------------------------------------ #
    #  2. OWW custom model                                                 #
    # ------------------------------------------------------------------ #

    async def _listen_oww_custom(self, callback):
        """Custom .onnx model bilan real-time detection."""
        try:
            model = OWWModel(wakeword_model_paths=[self._oww_model_path])
            key   = list(model.predict(np.zeros(CHUNK_SAMPLES, dtype=np.int16)).keys())[0]
            threshold = get_config().get("wake_word", {}).get("sensitivity", 0.5)
            logger.info("oww_custom_loaded", model=Path(self._oww_model_path).name, key=key)
        except Exception as e:
            logger.error("oww_custom_failed", error=str(e))
            await self._listen_energy_stt(callback)
            return

        proc = subprocess.Popen(
            ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE", "-r", "16000", "-c", "1", "-q", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        chunk_bytes = CHUNK_SAMPLES * 2

        try:
            while self.is_listening:
                raw = await asyncio.to_thread(proc.stdout.read, chunk_bytes)
                if not raw or len(raw) < chunk_bytes:
                    await asyncio.sleep(0.01)
                    continue

                audio = np.frombuffer(raw, dtype=np.int16)
                pred  = await asyncio.to_thread(model.predict, audio)
                score = pred.get(key, 0.0)

                if score > threshold:
                    now = time.time()
                    if now - self._last_trigger > self.cooldown:
                        self._last_trigger = now
                        logger.info("wake_word_detected",
                                    keyword=self.keyword, score=f"{score:.3f}",
                                    method="oww_custom")
                        await callback()
                        try:
                            model.reset()
                        except Exception:
                            pass

        except Exception as e:
            logger.error("oww_listen_error", error=str(e))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    # ------------------------------------------------------------------ #
    #  3. Local SVM model                                                   #
    # ------------------------------------------------------------------ #

    async def _listen_local_svm(self, callback):
        """MFCC+SVM model bilan real-time detection (~0.5s latency)."""
        import pickle
        from python_speech_features import mfcc as compute_mfcc

        try:
            with open(self._local_model_path, "rb") as f:
                saved = pickle.load(f)
            model      = saved["model"]
            sr         = saved["sr"]
            chunk_sec  = saved["chunk_sec"]
            n_mfcc     = saved["n_mfcc"]
            logger.info("local_svm_loaded", path=self._local_model_path)
        except Exception as e:
            logger.error("local_svm_load_failed", error=str(e))
            await self._listen_energy_stt(callback)
            return

        chunk_samples = int(sr * chunk_sec)
        chunk_bytes   = chunk_samples * 2
        threshold     = get_config().get("wake_word", {}).get("sensitivity", 0.5)

        def extract(audio_int16):
            audio = audio_int16.astype(np.float32) / 32768.0
            if len(audio) < chunk_samples:
                audio = np.pad(audio, (0, chunk_samples - len(audio)))
            else:
                audio = audio[:chunk_samples]
            m = compute_mfcc(audio, samplerate=sr, numcep=n_mfcc, nfilt=26,
                             winlen=0.025, winstep=0.01, appendEnergy=True)
            def delta(feat, N=2):
                n = len(feat)
                d = np.zeros_like(feat)
                for t in range(n):
                    num = sum(k*(feat[min(t+k,n-1)]-feat[max(t-k,0)]) for k in range(1,N+1))
                    d[t] = num / (2*sum(k*k for k in range(1,N+1)))
                return d
            d1 = delta(m); d2 = delta(d1)
            feat = np.concatenate([m, d1, d2], axis=1)
            return np.concatenate([feat.mean(0), feat.std(0)])

        proc = subprocess.Popen(
            ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE",
             "-r", str(sr), "-c", "1", "-q", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

        # Sliding buffer: har 0.2s yangi audio — tez detection
        step_sec  = 0.2
        step_samp = int(sr * step_sec)
        step_bytes = step_samp * 2
        buf = np.zeros(chunk_samples, dtype=np.int16)

        # Startup: 1.5s kutish — arecord boshlanganda shovqin/echo oldinlash
        warmup_reads = int(chunk_sec / step_sec) + 3  # ~1.5s extra
        for _ in range(warmup_reads):
            raw = await asyncio.to_thread(proc.stdout.read, step_bytes)
            if raw:
                new_s = np.frombuffer(raw, dtype=np.int16)
                buf = np.roll(buf, -len(new_s))
                buf[-len(new_s):] = new_s

        logger.info("local_svm_ready", threshold=threshold)
        # Ketma-ket frame larda confirm qilish (false positive kamaytirish)
        consec = 0
        CONFIRM_FRAMES = 3  # 3 ketma-ket frame >=threshold → trigger (0.6s)
        # RMS gate: hozirgi mic uchun 0.003 normalized
        RMS_GATE = 0.003

        try:
            while self.is_listening:
                raw = await asyncio.to_thread(proc.stdout.read, step_bytes)
                if not raw or len(raw) < step_bytes:
                    await asyncio.sleep(0.01)
                    continue

                new_samples = np.frombuffer(raw, dtype=np.int16)
                buf = np.roll(buf, -len(new_samples))
                buf[-len(new_samples):] = new_samples

                # RMS gate: fon shovqin filtrlanadi
                rms = float(np.sqrt(np.mean(buf.astype(np.float32)**2))) / 32768.0
                if rms < RMS_GATE:
                    consec = 0
                    continue

                try:
                    feat = await asyncio.to_thread(extract, buf.copy())
                    prob = await asyncio.to_thread(
                        lambda f=feat: model.predict_proba([f])[0][1]
                    )
                except Exception:
                    consec = 0
                    continue

                if prob >= threshold:
                    consec += 1
                else:
                    consec = 0

                if consec >= CONFIRM_FRAMES:
                    consec = 0
                    now = time.time()
                    if now - self._last_trigger > self.cooldown:
                        self._last_trigger = now
                        logger.info("wake_word_detected",
                                    keyword=self.keyword,
                                    prob=f"{prob:.3f}",
                                    method="local_svm")
                        # arecord ni to'xtatamiz — command recording uchun device bo'shatish
                        proc.terminate()
                        try:
                            proc.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        await callback()
                        # arecord ni qayta boshlaymiz
                        proc = subprocess.Popen(
                            ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE",
                             "-r", str(sr), "-c", "1", "-q", "-"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        )
                        buf = np.zeros(chunk_samples, dtype=np.int16)
                        for _ in range(warmup_reads):
                            raw = await asyncio.to_thread(proc.stdout.read, step_bytes)
                            if raw:
                                ns = np.frombuffer(raw, np.int16)
                                buf = np.roll(buf, -len(ns)); buf[-len(ns):] = ns

        except Exception as e:
            logger.error("local_svm_listen_error", error=str(e))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    # ------------------------------------------------------------------ #
    #  3. Energy + STT zahira (Whisper-tiny)                               #
    # ------------------------------------------------------------------ #

    async def _listen_keyboard(self, callback):
        """Enter tugmasi = wake word (USB mic bilan ishlatish uchun)."""
        import sys, termios, tty

        logger.info("keyboard_wake_ready", hint="Enter = gapiring")
        print("\n  ┌─────────────────────────────┐")
        print("  │  Enter tugmasi = 'Bender'   │")
        print("  │  Ctrl+C = chiqish           │")
        print("  └─────────────────────────────┘\n")

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            while self.is_listening:
                # Non-blocking read with asyncio
                char = await asyncio.to_thread(sys.stdin.read, 1)
                if char in ('\r', '\n', ' '):  # Enter yoki Space
                    now = time.time()
                    if now - self._last_trigger > self.cooldown:
                        self._last_trigger = now
                        logger.info("wake_word_detected",
                                    keyword=self.keyword, method="keyboard")
                        await callback()
                elif char == '\x03':  # Ctrl+C
                    break
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

    async def _listen_energy_stt(self, callback):
        """Energy + Whisper-tiny zahira (2s chunk)."""
        from alisa.voice.stt import transcribe
        from alisa.voice.audio_io import _apply_noise_reduction

        import tempfile, wave as wv

        logger.info("energy_stt_fallback", threshold=self.energy_threshold)
        last_trigger = 0.0

        while self.is_listening:
            try:
                tmp = tempfile.NamedTemporaryFile(
                    suffix=".wav", delete=False, dir="/dev/shm")
                tmp_path = tmp.name
                tmp.close()

                rec = subprocess.run(
                    ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE",
                     "-r", "16000", "-c", "1", "-d", "2", tmp_path],
                    capture_output=True, timeout=5,
                )
                if rec.returncode != 0:
                    Path(tmp_path).unlink(missing_ok=True)
                    await asyncio.sleep(0.1)
                    continue

                # Noise reduction → energy check
                cleaned = _apply_noise_reduction(tmp_path)
                try:
                    with wv.open(cleaned) as wf:
                        frames = wf.readframes(wf.getnframes())
                    samples = np.frombuffer(frames, np.int16).astype(np.float32)
                    rms = float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0
                except Exception:
                    rms = 0

                if rms < self.energy_threshold:
                    Path(cleaned).unlink(missing_ok=True)
                    continue

                now = time.time()
                if now - last_trigger < 1.0:
                    Path(cleaned).unlink(missing_ok=True)
                    continue

                with open(cleaned, "rb") as f:
                    wav_bytes = f.read()
                Path(cleaned).unlink(missing_ok=True)

                text = await asyncio.to_thread(transcribe, wav_bytes, True)
                logger.info("stt_check", rms=f"{rms:.0f}", transcript=text[:40] if text else "(bo'sh)")

                # Exact yoki fuzzy match (edit distance <= 2)
                from difflib import SequenceMatcher
                def _is_wake(txt, keywords):
                    words = txt.lower().split()
                    for w in words:
                        for kw in keywords:
                            if kw in w or w in kw:
                                return True
                            r = SequenceMatcher(None, w, kw).ratio()
                            if r >= 0.75 and len(w) >= 4:
                                return True
                    return False

                if _is_wake(text, self.keywords):
                    last_trigger = time.time()
                    logger.info("wake_word_detected",
                                keyword=self.keyword, transcript=text,
                                method="energy_stt")
                    await callback()

            except Exception as e:
                logger.error("energy_stt_error", error=str(e))
                await asyncio.sleep(1.0)


async def detect_wake_word(callback):
    detector = WakeWordDetector()
    await detector.start_listening(callback)
