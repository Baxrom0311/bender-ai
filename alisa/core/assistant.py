"""Main Bender AI Assistant loop."""

import asyncio
import re
from pathlib import Path

import structlog

from alisa.core.config import get_config
from alisa.core.memory_manager import get_memory_manager
from alisa.core.language import detect_language, get_system_prompt
from alisa.voice.wake_word import detect_wake_word
from alisa.voice.audio_io import async_record_audio, async_play_audio, record_audio, play_audio, async_record_until_silence, async_stop_playing
from alisa.voice.stt import transcribe
from alisa.voice.tts import synthesize
from alisa.brain.llm_manager import LLMManager
from alisa.brain.memory import get_memory
from alisa.brain.online import async_handle_special_queries, async_is_online
from alisa.services.profiler import get_profiler, AsyncProfiledOperation
from alisa.services.error_recovery import get_recovery_manager, with_error_recovery, ErrorRecoveryContext, ErrorSeverity
from alisa.services.performance_monitor import get_performance_monitor

logger = structlog.get_logger()

_DEBUG_AUDIO_DIR = Path("/tmp/bender_audio")


def _save_debug_audio(audio_bytes: bytes, idx: int) -> None:
    """Har bir interaksiyaning audio ni saqlash (debug uchun)."""
    try:
        _DEBUG_AUDIO_DIR.mkdir(exist_ok=True)
        # Eski fayllarni o'chirish (faqat oxirgi 5 ta saqlash)
        files = sorted(_DEBUG_AUDIO_DIR.glob("*.wav"))
        for old in files[:-4]:
            old.unlink(missing_ok=True)
        from datetime import datetime
        ts = datetime.now().strftime("%H%M%S")
        out = _DEBUG_AUDIO_DIR / f"{ts}_rec{idx:03d}.wav"
        out.write_bytes(audio_bytes)
    except Exception:
        pass


async def async_generate(prompt: str, system_prompt: str = None) -> str:
    """Async LLM generation function for testing compatibility."""
    from alisa.brain.llm_manager import get_llm_manager
    llm_manager = get_llm_manager()
    return await llm_manager.generate(prompt, system_prompt or ALISA_SYSTEM_PROMPT_UZ)

_STT_GARBAGE = {
    # Whisper bir so'z artefaktlari
    "thank you", "bye", "bye bye", "you", "the", "a",
    "[blank_audio]", "[silence]", "[music]", "(music)", "(applause)",
    "...", ". . .",
    # O'zbek/Rus noaniq shovqin
    "э", "эм", "ну", "м", "мм", "хм", "uh", "um", "ah", "hmm",
}

# Ko'p so'zli Whisper hallyutsinatsiyalari
_STT_GARBAGE_PHRASES = (
    "thank you for watching",
    "thank you for listening",
    "thanks for watching",
    "thanks for listening",
    "subtitles by",
    "music by",
    "like and subscribe",
    "please subscribe",
    "don't forget to subscribe",
    "see you next time",
    "have a nice day",
)
_MIN_WORDS = 1
_MIN_CHARS = 2


def _clean_stt_text(text: str) -> str:
    """STT natijasini tekshirish: garbage → '' qaytaradi, normal → tozalangan matn."""
    if not text:
        return ""
    t = text.strip()
    t_lower = t.lower().strip(".,!?;: ")
    if not t_lower or len(t_lower) < _MIN_CHARS:
        return ""
    if t_lower in _STT_GARBAGE:
        return ""
    if any(t_lower.startswith(p) or t_lower == p for p in _STT_GARBAGE_PHRASES):
        return ""
    # Faqat raqamlar / tinish belgilari
    import re
    if re.fullmatch(r"[\d\s.,!?;:\-–—]+", t_lower):
        return ""
    # Kamida 1 harf bo'lishi shart
    if not re.search(r"[a-zA-Zа-яА-Яa-zA-ZўқғҳÀ-ÿ]", t):
        return ""
    return t


# Til bo'yicha "tushunmadim" javoblari
_DIDNT_UNDERSTAND = {
    "uz": "Kechirasiz, tushunmadim. Qaytadan aytasizmi?",
    "ru": "Извините, не понял. Повторите, пожалуйста?",
    "en": "Sorry, I didn't understand. Could you repeat that?",
}

# LLM xato javob belgilari (qayta so'rash kerak)
_LLM_FAILURE_MARKERS = {
    "kechirasiz, javob bera olmadim",
    "извините, не могу ответить",
    "sorry, i cannot",
    "i don't know",
    "bilmayman",
}

ALISA_SYSTEM_PROMPT_UZ = (
    "Sen Bender — aqlli yordamchisan. "
    "Har qanday savolga javob ber: bilim, hisob, tarjima, maslahat, suhbat. "
    "Foydalanuvchi qaysi tilda gapirsa, shu tilda javob ber. "
    "Javob 1-2 gap, qisqa va aniq."
)


class BenderAssistant:
    """Main Bender AI Assistant."""
    
    def __init__(self):
        import time
        start_time = time.time()
        
        self.config = get_config()
        self.is_running = False
        self.memory = get_memory()
        self.memory_manager = get_memory_manager()
        self.interaction_count = 0
        self.profiler = get_profiler()
        self.recovery_manager = get_recovery_manager()
        self.performance_monitor = get_performance_monitor()
        self.llm_manager = LLMManager()
        self._busy = False        # hozir jarayon bor
        self._barge_in = False    # yangi wake word keldi, to'xtat
        self._last_interaction = 0.0  # oxirgi interaksiya vaqti

        # Ollama ga o'tganda ovozli xabar
        async def _offline_notify():
            audio_path = await asyncio.to_thread(
                synthesize, "Oflayn rejim. Javob tayyorlanmoqda, kuting.", "uz"
            )
            if audio_path:
                await async_play_audio(audio_path)
                from pathlib import Path as _P; _P(audio_path).unlink(missing_ok=True)
        self.llm_manager._offline_notify_cb = _offline_notify
        
        init_time = time.time() - start_time
        logger.info("assistant_initialized", init_time_ms=int(init_time * 1000), 
                   provider_count=len(self.llm_manager.providers))
        
    async def start(self):
        """Start the assistant main loop."""
        self.is_running = True
        logger.info("alisa_assistant_started")

        # Pre-warm Ollama model in background to reduce first-response latency
        asyncio.create_task(self.llm_manager.warmup())

        try:
            await detect_wake_word(self._handle_wake_word)
        except Exception as e:
            logger.error("assistant_error", error=str(e))
        finally:
            self.is_running = False
            from alisa.brain.online import aclose as _close_http
            await _close_http()
            logger.info("alisa_assistant_stopped")
    
    def stop(self):
        """Stop the assistant."""
        self.is_running = False
        
    async def _think(self, text: str, from_voice: bool = False) -> tuple[str, str]:
        """Shared thinking logic. Returns (response, lang)."""
        lang = detect_language(text)

        # 0. Intent detection — tez buyruqlar LLM siz
        from alisa.brain.intent_detector import detect_intent
        intent_result = detect_intent(text, lang=lang)
        if intent_result:
            _, response = intent_result
            self.memory.add_message("user", text)
            self.memory.add_message("assistant", response)
            return response, lang

        # 0.5 Home Assistant buyruq tekshirish
        try:
            from alisa.services.home_assistant import handle_ha_command
            ha_response = await handle_ha_command(text)
            if ha_response:
                self.memory.add_message("user", text)
                self.memory.add_message("assistant", ha_response)
                return ha_response, lang
        except Exception:
            pass

        # 1. System prompt tilga qarab
        system_prompt = get_system_prompt(lang)

        # 2. Online maxsus so'rovlar (ob-havo, yangiliklar)
        if await async_is_online():
            special_response = await async_handle_special_queries(text)
            if special_response:
                self.memory.add_message("user", text)
                self.memory.add_message("assistant", special_response)
                return special_response, lang

        # 3. Xotirani yangilash
        self.memory.add_message("user", text)

        # 4. Context olish
        context = self.memory.get_context()

        # 5. LLM javob generatsiya
        if context:
            prompt = f"{context}\nFoydalanuvchi: {text}"
        else:
            prompt = text

        response = await self.llm_manager.generate(prompt, system_prompt=system_prompt)

        # "Bender:" prefiksini olib tashlash
        import re as _re
        response = _re.sub(r"^(Bender|Alisa|Assistant)\s*:\s*", "", response, flags=_re.IGNORECASE).strip()

        # LLM xato qaytarsa → til bo'yicha "tushunmadim"
        if not response or response.lower().strip() in _LLM_FAILURE_MARKERS:
            response = _DIDNT_UNDERSTAND.get(lang, _DIDNT_UNDERSTAND["uz"])

        self.memory.add_message("assistant", response)
        return response, lang

    async def _stream_voice_response(self, text: str) -> tuple[str, str]:
        """Stream LLM response, synthesize and play sentence by sentence.

        Returns (full_response, lang) after playback completes.
        Cuts perceived latency by starting TTS on the first sentence
        while the rest of the response is still being generated.
        """
        lang = detect_language(text)

        # Fast-path: intent / HA / online (non-LLM) — no streaming needed
        from alisa.brain.intent_detector import detect_intent
        intent_result = detect_intent(text, lang=lang)
        if intent_result:
            _, response = intent_result
            self.memory.add_message("user", text)
            self.memory.add_message("assistant", response)
            audio_path = await asyncio.to_thread(synthesize, response, lang)
            if audio_path and Path(audio_path).exists():
                await async_play_audio(audio_path)
                Path(audio_path).unlink(missing_ok=True)
            return response, lang

        try:
            from alisa.services.home_assistant import handle_ha_command
            ha_response = await handle_ha_command(text)
            if ha_response:
                self.memory.add_message("user", text)
                self.memory.add_message("assistant", ha_response)
                audio_path = await asyncio.to_thread(synthesize, ha_response, lang)
                if audio_path and Path(audio_path).exists():
                    await async_play_audio(audio_path)
                    Path(audio_path).unlink(missing_ok=True)
                return ha_response, lang
        except Exception:
            pass

        system_prompt = get_system_prompt(lang)

        if await async_is_online():
            special = await async_handle_special_queries(text)
            if special:
                self.memory.add_message("user", text)
                self.memory.add_message("assistant", special)
                audio_path = await asyncio.to_thread(synthesize, special, lang)
                if audio_path and Path(audio_path).exists():
                    await async_play_audio(audio_path)
                    Path(audio_path).unlink(missing_ok=True)
                return special, lang

        self.memory.add_message("user", text)
        context = self.memory.get_context()
        prompt = f"{context}\nFoydalanuvchi: {text}" if context else text

        # Stream LLM → sentence-by-sentence TTS pipeline
        buf = ""
        full_response = ""
        _sent_re = re.compile(r'(?<=[.!?])\s+')

        async def _play_sentence(sentence: str):
            if self._barge_in:
                return
            audio_path = await asyncio.to_thread(synthesize, sentence, lang)
            if audio_path and Path(audio_path).exists() and not self._barge_in:
                await async_play_audio(audio_path)
                Path(audio_path).unlink(missing_ok=True)

        play_task: asyncio.Task | None = None

        async for chunk in self.llm_manager.stream_generate(prompt, system_prompt):
            if self._barge_in:
                break
            buf += chunk
            full_response += chunk

            # Split on sentence boundaries; keep last (possibly incomplete) piece
            parts = _sent_re.split(buf)
            if len(parts) > 1:
                for sentence in parts[:-1]:
                    sentence = sentence.strip()
                    if sentence and len(sentence.split()) >= 2:
                        if play_task:
                            await play_task
                        play_task = asyncio.create_task(_play_sentence(sentence))
                buf = parts[-1]

        # Play any remaining text
        if buf.strip() and not self._barge_in:
            sentence = buf.strip()
            if play_task:
                await play_task
            play_task = asyncio.create_task(_play_sentence(sentence))

        if play_task:
            await play_task

        # Clean response
        full_response = re.sub(
            r"^(Bender|Alisa|Assistant)\s*:\s*", "", full_response, flags=re.IGNORECASE
        ).strip()

        if not full_response or full_response.lower().strip() in _LLM_FAILURE_MARKERS:
            full_response = _DIDNT_UNDERSTAND.get(lang, _DIDNT_UNDERSTAND["uz"])

        self.memory.add_message("assistant", full_response)
        return full_response, lang

    async def _handle_wake_word(self):
        """Handle wake word detection — barcha stsenariylar."""
        # --- Barge-in: TTS chalayotgan bo'lsa to'xtat ---
        if self._busy:
            self._barge_in = True
            await async_stop_playing()
            await asyncio.sleep(0.15)
            logger.info("barge_in_triggered")

        self._busy = True
        self._barge_in = False

        async with ErrorRecoveryContext("voice_pipeline", ErrorSeverity.HIGH):
            async with self.performance_monitor.measure("voice_interaction", track_memory=True):
                try:
                    self.interaction_count += 1
                    if self.interaction_count % 10 == 0:
                        if self.memory_manager.monitor_and_cleanup():
                            logger.info("memory_cleanup_performed")

                    # Uzoq jim bo'lsa (10 daqiqa) — conversation xotirasini tozalash
                    import time as _time
                    idle_timeout = self.config.get("assistant", {}).get("idle_reset_min", 10) * 60
                    if self._last_interaction > 0 and (_time.time() - self._last_interaction) > idle_timeout:
                        self.memory.clear()
                        logger.info("conversation_reset_idle")

                    # 1. Tasdiq ovozi (config dan olinadi, default: ding.wav)
                    a_cfg = self.config.get("assistant", {})
                    snd_name = a_cfg.get("confirmation_sound", "ding.wav")
                    root = Path(__file__).parent.parent.parent
                    signal = root / snd_name
                    if not signal.exists():
                        signal = root / "ding.wav"
                    if not signal.exists():
                        signal = root / "beep16k.wav"
                    if signal.exists():
                        await async_play_audio(str(signal))
                    # Ding ovozi tugaguncha kutish
                    await asyncio.sleep(0.5)

                    # 2. Tinglash — WebRTC stabilizatsiyadan keyin threshold yuqori
                    # Background adapted: ~200-300 RMS, Speech: ~1200+
                    # 0.015 = 491 raw → bg filtrlanadi, nutq o'tadi
                    max_sec  = a_cfg.get("listen_max_sec", 15.0)
                    sil_ms   = int(a_cfg.get("listen_silence_ms", 1200))
                    timeout  = a_cfg.get("listen_start_timeout", 8.0)
                    logger.info("listening", max_sec=max_sec, silence_ms=sil_ms)
                    async with AsyncProfiledOperation(self.profiler, "audio_recording"):
                        threshold = a_cfg.get("energy_threshold_rms", 0.002)
                        audio_data = await async_record_until_silence(
                            max_sec=max_sec,
                            silence_ms=sil_ms,
                            start_timeout_sec=timeout,
                            energy_threshold_rms=threshold
                        )

                    # Gapirmadi → "Ha?" deysin, yana bir marta kut
                    if not audio_data:
                        logger.info("no_speech_first_attempt")
                        _ha = Path(__file__).parent.parent.parent / "ha.wav"
                        if _ha.exists():
                            await async_play_audio(str(_ha))
                        audio_data = await async_record_until_silence(
                            max_sec=6.0, silence_ms=1000,
                            start_timeout_sec=6.0, energy_threshold_rms=0.006
                        )
                        if not audio_data:
                            return

                    if self._barge_in:
                        return

                    # Debug: audio ni saqlash (eshitish uchun)
                    _save_debug_audio(audio_data, self.interaction_count)

                    # 3. STT
                    logger.info("transcribing")
                    async with AsyncProfiledOperation(self.profiler, "speech_transcription"):
                        text = await asyncio.to_thread(transcribe, audio_data)

                    clean = _clean_stt_text(text)
                    if not clean:
                        logger.info("stt_garbage", raw=repr(text[:40]))
                        return

                    logger.info("stt_done", text=clean)
                    if self._barge_in:
                        return

                    # 4. LLM stream → 5. TTS pipeline (birinchi gap tayyor bo'lishi bilan ijro)
                    async with AsyncProfiledOperation(self.profiler, "llm_tts_pipeline"):
                        response, lang = await self._stream_voice_response(clean)

                    self._last_interaction = _time.time()
                    logger.info("response_done", lang=lang, preview=response[:50])

                except Exception as e:
                    logger.error("conversation_error", error=str(e))
                finally:
                    self._busy = False
                    self._barge_in = False
    
    async def process_text(self, text: str) -> str:
        """Process text input directly."""
        async with ErrorRecoveryContext("text_processing", ErrorSeverity.MEDIUM):
            async with self.performance_monitor.measure("text_processing"):
                try:
                    # Validate input explicitly
                    if not text or not isinstance(text, str):
                        return "Kechirasiz, javob bera olmadim."
                    
                    # Use shared thinking logic
                    async with self.performance_monitor.measure("text_llm_generation"):
                        response, lang = await self._think(text)

                    logger.info("text_processed", input=text, lang=lang, response=response[:60])
                    return response
                except Exception as e:
                    logger.error("text_processing_error", error=str(e))
                    return "Kechirasiz, javob bera olmadim."


async def main():
    """Main entry point."""
    assistant = BenderAssistant()
    
    try:
        await assistant.start()
    except KeyboardInterrupt:
        logger.info("shutdown_requested")
        assistant.stop()


if __name__ == "__main__":
    asyncio.run(main())
