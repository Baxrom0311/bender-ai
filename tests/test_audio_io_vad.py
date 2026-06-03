"""Tests for VAD/silence detection in audio_io module (ALSA-based)."""

from unittest.mock import patch, MagicMock, Mock
import numpy as np
import io
import wave

import pytest
from alisa.core.config import reset_config


def test_webrtc_processor_available():
    """WebRTC processor initializes when library is available."""
    reset_config()
    from alisa.voice.audio_io import WebRTCProcessor
    proc = WebRTCProcessor(agc_level=2, ns_level=2)
    # Should have available property
    assert isinstance(proc.available, bool)


def test_webrtc_processor_process_passthrough():
    """WebRTC processor passes through data when unavailable."""
    reset_config()
    from alisa.voice.audio_io import WebRTCProcessor
    with patch('alisa.voice.audio_io._WEBRTC_OK', False):
        proc = WebRTCProcessor.__new__(WebRTCProcessor)
        proc._apm = None
        proc._buf = bytearray()
        data = b'\x01\x02' * 160
        result = proc.process(data)
        assert result == data


@patch("alisa.voice.audio_io.subprocess.Popen")
def test_record_until_silence_returns_bytes(mock_popen):
    """record_until_silence returns WAV bytes."""
    reset_config()

    # Create fake audio data (speech then silence)
    speech = np.ones(16000, dtype=np.int16) * 3000
    silence = np.zeros(8000, dtype=np.int16)
    all_audio = np.concatenate([speech, silence])

    # Mock arecord process
    mock_proc = MagicMock()
    mock_proc.stdout.read = MagicMock(side_effect=[
        all_audio.tobytes(),
        b"",  # EOF
    ])
    mock_proc.poll.return_value = None
    mock_proc.terminate.return_value = None
    mock_proc.wait.return_value = 0
    mock_popen.return_value = mock_proc

    from alisa.voice.audio_io import record_until_silence
    result = record_until_silence(max_sec=2.0, silence_ms=500)
    assert isinstance(result, bytes)
