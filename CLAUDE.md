# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Alisa is a local Uzbek-language voice assistant running on Raspberry Pi 5 (8GB RAM). It supports voice, Telegram bot, and reception modes. The codebase also contains an AI agent orchestrator (`ai_orchestrator/`) for running Kiro+Codex build loops — that is a separate tool, not part of the voice assistant itself.

## Commands

**Run the assistant:**
```bash
# Via start script (recommended — sets up audio, Ollama, noise profile)
bash start.sh

# Direct (voice mode only)
.venv/bin/python main.py --mode voice

# Other modes: telegram, reception, all
.venv/bin/python main.py --mode all --log-level DEBUG
```

**Run tests:**
```bash
.venv/bin/python -m pytest tests/
.venv/bin/python -m pytest tests/test_assistant.py -v   # single file
.venv/bin/python -m pytest tests/ -k "test_llm" -v      # filter by name
```

**Service management (user systemd):**
```bash
systemctl --user status alisa
systemctl --user restart alisa
journalctl --user -u alisa -f
```

**Noise recalibration:**
```bash
bash recalibrate.sh
```

**AI orchestrator (separate tool):**
```bash
.venv/bin/python ai_orchestrator/orchestrator.py --config agentloop.toml
.venv/bin/python ai_orchestrator/orchestrator.py --dry-run --skip-preflight
```

## Configuration

Copy `config.yaml.example` to `config.yaml` and fill in API keys. Key sections:

- `stt.model` — faster-whisper model ID (default: `BlueRaccoon/whisper-small-uz`, a fine-tuned Uzbek model)
- `tts.engine` — `espeak` (offline), `online` (edge-tts→espeak), or `auto` (try online first)
- `wake_word` — detection method priority: Porcupine → openWakeWord → energy+STT
- `llm.providers` — ordered list; providers without `api_key` are silently skipped
- `audio.input_device_name` / `audio.output_device_name` — override auto-detected ALSA devices
- `telegram.bot_token` / `TELEGRAM_BOT_TOKEN` env var — required for Telegram mode
- `home_assistant.url` + `home_assistant.token` — optional HA REST API integration

## Architecture

### Voice pipeline (single interaction cycle)
```
Wake word detected
  → async_record_until_silence()   [audio_io.py — arecord subprocess]
  → transcribe()                   [stt.py — faster-whisper singleton]
  → _clean_stt_text()              [filters Whisper hallucinations]
  → AlisaAssistant._think()        [assistant.py]
      → detect_intent()            [brain/intent_detector.py — fast keyword matching]
      → handle_ha_command()        [services/home_assistant.py — HA REST]
      → async_handle_special_queries()  [brain/online.py — weather/news]
      → LLMManager.generate()      [brain/llm_manager.py — fallback chain]
  → synthesize()                   [voice/tts.py — edge-tts or espeak-ng]
  → async_play_audio()             [audio_io.py — aplay subprocess]
```

### Key modules

**`alisa/core/`** — Singleton infrastructure
- `config.py` — `get_config()` loads `config.yaml`, returns cached dict
- `assistant.py` — `AlisaAssistant`: main loop, `_think()` shared by voice and Telegram
- `language.py` — `detect_language()` (uz/ru/en), `get_system_prompt(lang)`
- `memory_manager.py` — periodic cleanup of in-memory conversation history

**`alisa/voice/`** — Audio pipeline
- `audio_io.py` — all audio via `arecord`/`aplay` subprocesses (sounddevice/portaudio fails on this hardware)
- `wake_word.py` — `WakeWordDetector`: tries Porcupine → openWakeWord → energy+STT in order
- `stt.py` — `transcribe()`: faster-whisper singleton, falls back to whisper.cpp subprocess
- `tts.py` — `synthesize()`: edge-tts (online) or espeak-ng (offline), outputs 16kHz WAV to `/tmp/alisa_tts/`
- `dialect_normalizer.py` — post-processes STT output for Uzbek dialect variants

**`alisa/brain/`** — Intelligence
- `llm_manager.py` — `LLMManager`: tries providers in config order, remembers last successful, has `warmup()` for cold-start
- `providers/` — one file per provider: openai, gemini, deepseek, grok, claude, ollama (all implement `base.LLMProvider`)
- `intent_detector.py` — fast local keyword matching before hitting LLM
- `memory.py` — sliding window conversation context
- `online.py` — weather and news queries via HTTP

**`alisa/services/`** — Integrations
- `home_assistant.py` — maps Uzbek voice commands to HA REST API calls
- `web_dashboard.py` — aiohttp status page on port 8080
- `scheduler.py` — daily news, health checks
- `error_recovery.py` — `ErrorRecoveryContext` async context manager, severity levels

**`alisa/telegram/`** — `AlisaBot` uses `assistant.process_text()` (same `_think()` logic as voice)

**`alisa/reception/`** — `ReceptionGreeter` for office reception use case

### Singleton pattern
All major components follow `get_X()` → cached global pattern: `get_config()`, `get_llm_manager()`, `get_memory()`, `get_profiler()`, `get_performance_monitor()`, `get_recovery_manager()`.

### Audio hardware note
`sounddevice`/PortAudio does not work reliably on this Pi hardware. All audio recording and playback must use `arecord`/`aplay` subprocesses via `audio_io.py`. Never replace these with sounddevice calls.

### LLM fallback chain
Providers are tried in the order listed in `config.yaml`. Providers with empty `api_key` are skipped at init. The last successful provider is tried first on the next request. Ollama gets `local_timeout_sec` (default 10s); all others get `timeout_sec` (default 5s).

### Wake word detection
Three engines tried in order:
1. **Porcupine** (`pvporcupine`) with custom `.ppn` model — most accurate, lowest CPU
2. **openWakeWord** with custom `.onnx` model — free, requires model file
3. **Energy+STT** — always available fallback, higher CPU, ~1.5s latency

Configure via `wake_word.porcupine_key`, `wake_word.porcupine_model`, `wake_word.oww_model` in config.yaml.
