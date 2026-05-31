"""Configuration and system validation for Bender AI Assistant."""

import subprocess
import shutil
from pathlib import Path
from typing import Dict, List, Tuple

import structlog

from alisa.core.config import get_config

logger = structlog.get_logger()


def validate_system() -> Tuple[bool, List[str]]:
    """Validate system configuration and dependencies."""
    config = get_config()
    issues = []
    warnings = []

    # --- STT: faster-whisper (primary, no binary needed) ---
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        issues.append("faster-whisper not installed: run pip install faster-whisper")

    # --- TTS: espeak-ng (offline fallback, always needed) ---
    if not shutil.which("espeak-ng"):
        issues.append("espeak-ng not found: run sudo apt install espeak-ng")

    # --- TTS: edge-tts (online primary) ---
    if not shutil.which("edge-tts"):
        warnings.append("edge-tts not found (online TTS unavailable): run pip install edge-tts")

    # --- TTS: ffmpeg (needed for edge-tts mp3→wav) ---
    if not shutil.which("ffmpeg"):
        warnings.append("ffmpeg not found (edge-tts mp3 conversion unavailable): run sudo apt install ffmpeg")

    # --- Audio output directory ---
    tts_output = Path(config.get("piper", {}).get("output_dir", "/tmp/alisa_tts"))
    try:
        tts_output.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        issues.append(f"Cannot create TTS output directory {tts_output}: {e}")

    # --- Audio devices ---
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        input_dev = config.get("audio", {}).get("input_device", None)
        output_dev = config.get("audio", {}).get("output_device", None)
        if input_dev is not None and int(input_dev) >= len(devices):
            issues.append(f"Audio input_device {input_dev} out of range (total devices: {len(devices)})")
        if output_dev is not None and int(output_dev) >= len(devices):
            issues.append(f"Audio output_device {output_dev} out of range (total devices: {len(devices)})")
    except Exception as e:
        warnings.append(f"Audio device check failed: {e}")

    # --- Ollama (LLM backend, optional but expected) ---
    try:
        import httpx
        ollama_url = config.get("ollama", {}).get("url", "http://localhost:11434")
        resp = httpx.get(f"{ollama_url}/api/tags", timeout=3.0)
        if resp.status_code != 200:
            warnings.append(f"Ollama not responding at {ollama_url} — start with: ollama serve")
    except Exception:
        warnings.append("Ollama not running — start with: ollama serve")

    # --- whisper.cpp fallback binary (optional — only needed if faster-whisper fails) ---
    whisper_binary = config.get("whisper", {}).get("binary", "")
    if whisper_binary and not shutil.which(whisper_binary) and not Path(whisper_binary).exists():
        warnings.append(f"whisper.cpp fallback binary not found: {whisper_binary}")

    # --- Telegram ---
    if config.get("telegram", {}).get("bot_token") and not config.get("telegram", {}).get("chat_id"):
        warnings.append("Telegram bot_token set but chat_id missing")

    if warnings:
        logger.warning("system_validation_warnings", warnings=warnings)

    is_valid = len(issues) == 0

    if is_valid:
        logger.info("system_validation_passed")
    else:
        logger.warning("system_validation_failed", issues=issues)

    return is_valid, issues


def get_system_info() -> Dict[str, str]:
    """Get system information for diagnostics."""
    info = {}
    
    try:
        # Python version
        import sys
        info["python_version"] = sys.version.split()[0]
        
        # OS info
        import platform
        info["os"] = platform.system()
        info["architecture"] = platform.machine()
        
        # Memory info (Linux only)
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        info["total_memory"] = line.split()[1] + " kB"
                        break
        except FileNotFoundError:
            info["total_memory"] = "unknown"
        
        # Disk space
        import shutil
        total, used, free = shutil.disk_usage("/")
        info["disk_free"] = f"{free // (1024**3)} GB"
        
        # Git info
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5
            )
            if result.returncode == 0:
                info["git_commit"] = result.stdout.strip()
        except Exception:
            info["git_commit"] = "unknown"
        
    except Exception as e:
        logger.error("system_info_error", error=str(e))
    
    return info
