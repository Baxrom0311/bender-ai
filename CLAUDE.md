# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

**Run the assistant:**
```bash
bash start.sh                                        # recommended — sets up audio, Ollama, noise profile
.venv/bin/python main.py --mode voice                # voice only
.venv/bin/python main.py --mode all --log-level DEBUG
```

**Run tests:**
```bash
.venv/bin/python -m pytest tests/
.venv/bin/python -m pytest tests/test_assistant.py -v   # single file
.venv/bin/python -m pytest tests/ -k "test_llm" -v      # filter by name
```

**Service management:**
```bash
systemctl --user status alisa
systemctl --user restart alisa
journalctl --user -u alisa -f
```

**Wake word model — collect samples and retrain:**
```bash
bash scripts/collect_bender.sh        # record new "bender" samples (USB mic)
.venv/bin/python scripts/train_local.py  # retrain MFCC+SVM → wake_models/bender_local.pkl
```

**Noise recalibration:**
```bash
bash scripts/recalibrate.sh
```

**AI orchestrator (separate agentic tool):**
```bash
.venv/bin/python ai_orchestrator/orchestrator.py --config agentloop.toml
.venv/bin/python ai_orchestrator/orchestrator.py --dry-run --skip-preflight
```

## Configuration

Copy `config.yaml.example` to `config.yaml`. Key sections:

- `stt.engine` — `gemini` (Gemini API primary + Whisper fallback), `whisper` (local only), `auto` (parallel race)
- `stt.model` — faster-whisper model ID (default: `tiny`; use `BlueRaccoon/whisper-small-uz` for better Uzbek WER)
- `tts.engine` — `espeak` (offline), `online`/`auto` (edge-tts → espeak-ng fallback)
- `wake_word.method` — `local_svm` (current, MFCC+SVM pkl), `porcupine`, `oww_custom`, `energy_stt`
- `wake_word.sensitivity` — SVM/OWW threshold (default 0.75); higher = fewer false positives
- `llm.providers` — ordered list; providers without `api_key` are silently skipped at init
- `audio.input_device` — `usb` (plughw auto-detect), `bluetooth`, `auto`, or explicit ALSA device
- `home_assistant.url` + `home_assistant.token` — optional HA REST API integration

## Architecture

### Voice pipeline (single interaction cycle)
```
detect_wake_word(callback)         [wake_word.py — WakeWordDetector]
  → local_svm: terminate arecord BEFORE callback, restart AFTER  ← critical device-release fix
  → _handle_wake_word()            [assistant.py — BenderAssistant]
      → async_play_audio(ding.wav) — confirmation beep
      → async_record_until_silence()  [audio_io.py — arecord subprocess + WebRTC AGC/NS]
      → if no speech: play ha.wav, retry once
      → transcribe()               [stt.py — Gemini API first, faster-whisper fallback]
      → _clean_stt_text()          [filters Whisper hallucinations / garbage tokens]
      → _think()                   [assistant.py]
          → detect_intent()        [brain/intent_detector.py — regex, 0ms, no LLM]
          → handle_ha_command()    [services/home_assistant.py — HA REST]
          → async_handle_special_queries()  [brain/online.py — weather/news]
          → LLMManager.generate()  [brain/llm_manager.py — ordered fallback chain]
      → synthesize()               [voice/tts.py — edge-tts or espeak-ng → /tmp/bender_tts/]
      → async_play_audio()         [audio_io.py — aplay subprocess]
```

### Key modules

**`alisa/core/`** — Singleton infrastructure
- `config.py` — `get_config()` loads `config.yaml`, returns cached dict
- `assistant.py` — `BenderAssistant`: main loop, `_think()` shared logic, barge-in (`_busy`/`_barge_in` flags), idle-reset after 10 min silence, debug audio saved to `/tmp/bender_audio/` (last 5 interactions)
- `language.py` — `detect_language()` (uz/ru/en), `get_system_prompt(lang)`
- `memory_manager.py` — periodic cleanup of in-memory conversation history

**`alisa/voice/`** — Audio pipeline
- `audio_io.py` — all audio via `arecord`/`aplay` (or `pw-record`/`pw-play` for PipeWire/BT) subprocesses. **Never replace with sounddevice/portaudio** — it fails on this hardware. Device auto-detected at startup into module-level `ALSA_INPUT`/`ALSA_OUTPUT`. `WebRTCProcessor` applies AGC+NS in 10ms frames.
- `wake_word.py` — `WakeWordDetector._detect_best_method()` picks: porcupine → oww_custom → **local_svm** (current) → energy_stt. `local_svm` uses MFCC+delta+delta-delta features, 0.2s sliding window, 3-frame confirmation, RMS gate 0.003.
- `stt.py` — `transcribe()`: Gemini API (primary, cloud, uz/ru/en auto), faster-whisper singleton (fallback/parallel), whisper.cpp subprocess (last resort). `engine=auto` runs both in parallel and picks the result with more words.
- `tts.py` — `synthesize()`: edge-tts (online) or espeak-ng (offline), outputs WAV to `/tmp/bender_tts/`
- `dialect_normalizer.py` — post-processes STT output for Uzbek dialect variants

**`alisa/brain/`** — Intelligence
- `llm_manager.py` — `LLMManager`: tries providers in config order, remembers `last_successful_provider`, tries it first on next request. Ollama gets `local_timeout_sec`; others get `timeout_sec`. Plays an "offline mode" TTS notification when falling back to Ollama.
- `providers/` — one file per provider (openai, gemini, deepseek, grok, claude, ollama), all implement `base.LLMProvider.generate()`
- `intent_detector.py` — regex-based fast path for time/date/greetings/volume/thanks (uz+ru+en). Returns `(intent, response)` or `None`. Runs before any LLM call.
- `memory.py` — sliding window conversation context (`get_memory()`)
- `online.py` — weather and news queries via HTTP

**`alisa/services/`** — Integrations
- `home_assistant.py` — maps Uzbek voice commands to HA REST API calls
- `web_dashboard.py` — aiohttp status page (default port 8085, disabled by default)
- `scheduler.py` — daily news, health checks (disabled by default)
- `error_recovery.py` — `ErrorRecoveryContext` async context manager with severity levels

**`alisa/reception/`** — `ReceptionGreeter` for office reception mode

**`ai_orchestrator/`** — Standalone agentic loop (separate from voice assistant), configured via `agentloop.toml`

### Singleton pattern
All major components use `get_X()` → cached global: `get_config()`, `get_llm_manager()`, `get_memory()`, `get_profiler()`, `get_performance_monitor()`, `get_recovery_manager()`. `BenderAssistant` itself is instantiated once in `BenderOrchestrator`.

### Critical: arecord device conflict
The `local_svm` wake word listener runs a continuous `arecord` subprocess. When wake word fires, this subprocess **must be terminated before** `callback()` is called, and restarted after it returns — otherwise `async_record_until_silence()` fails immediately with a device-busy error. See `wake_word.py:_listen_local_svm()`.

### LLM fallback chain
Providers tried in config order. Empty `api_key` → skipped at init. Last successful provider is tried first next time. Ollama system prompt is shortened to a terse Uzbek-only instruction (small model struggles with long prompts).

### STT chain
`engine=gemini`: Gemini first (10s timeout), falls back to faster-whisper on error/empty.
`engine=auto`: both run in parallel (ThreadPoolExecutor), winner = more words in result.
`wake_word_mode=True`: skips Gemini, uses faster-whisper with `vad_filter=False` and `language=None` (auto-detect) for faster short-word recognition.
Audio is normalized to target RMS 3000 before transcription; `/dev/shm` used for temp files to avoid SD card wear.
