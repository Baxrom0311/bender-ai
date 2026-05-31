"""Guest greeting and reception mode logic."""

import asyncio
import logging
from datetime import datetime

from ..core.config import get_config
from ..voice.stt import transcribe
from ..voice.tts import synthesize
from ..voice.audio_io import async_play_audio, async_record_until_silence
from ..brain.llm_manager import get_llm_manager
from .knowledge import KnowledgeBase

logger = logging.getLogger(__name__)


class ReceptionGreeter:
    """Handles guest greeting and reception mode."""

    def __init__(self):
        self.config    = get_config()
        self.knowledge = KnowledgeBase()
        self.is_active = False
        self.guest_log = []

    async def start_reception_mode(self):
        """Start reception mode — listen for guests."""
        self.is_active = True
        logger.info("Reception mode started")
        try:
            while self.is_active:
                audio_data = await async_record_until_silence(
                    max_sec=3.0,
                    silence_ms=800,
                    start_timeout_sec=2.0,
                    energy_threshold_rms=0.02
                )
                if audio_data:
                    await self._handle_guest()
                await asyncio.sleep(0.5)
        except Exception as e:
            logger.error(f"Reception mode error: {e}")
        finally:
            logger.info("Reception mode stopped")

    def stop_reception_mode(self):
        self.is_active = False

    async def _handle_guest(self):
        """Handle a detected guest."""
        logger.info("Guest detected")
        greeting = self.knowledge.get_greeting()
        await self._speak(greeting)

        visit_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.guest_log.append({"time": visit_time, "greeted": True})

        await self._handle_conversation()

    async def _handle_conversation(self):
        """Handle conversation with guest."""
        max_exchanges = self.config.get("reception", {}).get("max_conversation_exchanges", 3)

        for _ in range(max_exchanges):
            try:
                audio_data = await async_record_until_silence(
                    max_sec=8.0,
                    silence_ms=1000,
                    start_timeout_sec=3.0,
                    energy_threshold_rms=0.015
                )
                if not audio_data:
                    break

                question = await asyncio.to_thread(transcribe, audio_data)
                if not question or len(question.strip()) < 3:
                    break

                logger.info(f"Guest question: {question}")
                answer = self.knowledge.find_answer(question)

                if not answer:
                    system_prompt = (
                        "Siz reception xodimisiz. Qisqa va foydali javob bering. "
                        "Agar javob bilmasangiz, 'Kechirasiz, aniq ma'lumotim yo'q' deng."
                    )
                    answer = await get_llm_manager().generate(question, system_prompt=system_prompt)

                if not answer:
                    answer = self.knowledge.get_default_response()

                await self._speak(answer)
                await asyncio.sleep(2)

            except Exception as e:
                logger.error(f"Conversation error: {e}")
                break

    async def _speak(self, text: str):
        try:
            wav_path = synthesize(text)
            if wav_path:
                await async_play_audio(wav_path)
        except Exception as e:
            logger.error(f"Speech synthesis error: {e}")

    def get_guest_log(self) -> list:
        return self.guest_log.copy()

    def clear_guest_log(self):
        self.guest_log.clear()


async def async_generate(prompt: str, system_prompt: str = None) -> str:
    return await get_llm_manager().generate(
        prompt, system_prompt or "Siz reception xodimisiz. Qisqa va foydali javob bering."
    )
