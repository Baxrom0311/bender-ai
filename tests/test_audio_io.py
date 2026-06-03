"""Tests for alisa.voice.audio_io module (ALSA-based)."""

import asyncio
import wave
from unittest.mock import MagicMock, patch, Mock
from pathlib import Path

import numpy as np
import pytest

from alisa.core.config import reset_config


@patch("alisa.voice.audio_io.subprocess.run")
def test_record_audio_returns_wav_bytes(mock_run):
    """record_audio returns valid WAV bytes."""
    reset_config()
    import tempfile, io

    # Create a fake WAV file that arecord would produce
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
    wav_data = buf.getvalue()

    def fake_run(cmd, **kwargs):
        # Write wav data to the temp file path in cmd
        for arg in cmd:
            if arg.endswith('.wav') or '/dev/shm' in str(arg) or '/tmp' in str(arg):
                Path(arg).write_bytes(wav_data)
                break
        return Mock(returncode=0, stdout="", stderr="")

    mock_run.side_effect = fake_run

    from alisa.voice.audio_io import record_audio
    result = record_audio(duration_sec=1.0)

    assert len(result) > 44
    assert result[:4] == b"RIFF"


@patch("alisa.voice.audio_io.subprocess.run")
def test_record_audio_handles_error(mock_run):
    """record_audio returns empty bytes on error."""
    reset_config()
    mock_run.return_value = Mock(returncode=1, stdout="", stderr="error")

    from alisa.voice.audio_io import record_audio
    result = record_audio()

    assert result == b""


@patch("alisa.voice.audio_io.subprocess.Popen")
def test_play_audio(mock_popen, tmp_path):
    """play_audio calls aplay/pw-play subprocess."""
    reset_config()
    wav_path = str(tmp_path / "test.wav")
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(1600, dtype=np.int16).tobytes())

    mock_proc = MagicMock()
    mock_proc.wait.return_value = 0
    mock_popen.return_value = mock_proc

    from alisa.voice.audio_io import play_audio
    play_audio(wav_path)

    mock_popen.assert_called_once()


@pytest.mark.asyncio
@patch("alisa.voice.audio_io.record_audio")
async def test_async_record_audio_returns_wav_bytes(mock_record):
    """async_record_audio returns valid WAV bytes."""
    reset_config()
    buf = b"RIFF" + b"\x00" * 100
    mock_record.return_value = buf

    from alisa.voice.audio_io import async_record_audio
    result = await async_record_audio(duration_sec=1.0)

    assert result[:4] == b"RIFF"


@pytest.mark.asyncio
@patch("alisa.voice.audio_io.play_audio")
async def test_async_play_audio(mock_play, tmp_path):
    """async_play_audio calls play_audio in thread."""
    reset_config()
    wav_path = str(tmp_path / "test.wav")
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(1600, dtype=np.int16).tobytes())

    from alisa.voice.audio_io import async_play_audio
    await async_play_audio(wav_path)

    mock_play.assert_called_once_with(wav_path)
