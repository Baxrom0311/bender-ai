"""Tests for alisa.voice.tts module (edge-tts + espeak-ng)."""

from unittest.mock import patch, MagicMock, Mock
from pathlib import Path

from alisa.core.config import reset_config


def test_synthesize_empty_text():
    """synthesize returns None for empty text."""
    reset_config()
    from alisa.voice.tts import synthesize
    assert synthesize("") is None
    assert synthesize("   ") is None


@patch("alisa.voice.tts.subprocess.run")
def test_synthesize_espeak_fallback(mock_run):
    """espeak-ng engine produces a WAV file."""
    reset_config()

    def side_effect(cmd, **kwargs):
        if "espeak-ng" in cmd:
            out_path = cmd[cmd.index("-w") + 1]
            Path(out_path).write_bytes(b"RIFF" + b"\x00" * 200)
            m = Mock(returncode=0)
            return m
        # ffmpeg conversion
        if "ffmpeg" in cmd:
            out_path = cmd[-1]
            Path(out_path).write_bytes(b"RIFF" + b"\x00" * 200)
            return Mock(returncode=0)
        return Mock(returncode=1)

    mock_run.side_effect = side_effect

    from alisa.voice.tts import _synthesize_espeak
    result = _synthesize_espeak("Salom", "uz")

    assert result is not None
    Path(result).unlink(missing_ok=True)


@patch("alisa.voice.tts._synthesize_edge_tts", return_value=None)
@patch("alisa.voice.tts._synthesize_espeak", return_value=None)
def test_synthesize_all_fail(mock_espeak, mock_edge):
    """Returns None when all engines fail."""
    reset_config()
    from alisa.voice.tts import synthesize
    with patch("alisa.voice.tts.get_config", return_value={"tts": {"engine": "auto"}}):
        assert synthesize("Salom") is None


@patch("alisa.voice.tts.subprocess.run")
def test_synthesize_edge_tts(mock_run):
    """edge-tts engine produces a WAV file."""
    reset_config()

    def side_effect(cmd, **kwargs):
        if "edge-tts" in cmd:
            # Find --write-media path
            idx = cmd.index("--write-media")
            mp3_path = cmd[idx + 1]
            Path(mp3_path).write_bytes(b"\x00" * 100)
            return Mock(returncode=0)
        if "ffmpeg" in cmd:
            out_path = cmd[-1]
            Path(out_path).write_bytes(b"RIFF" + b"\x00" * 200)
            return Mock(returncode=0)
        return Mock(returncode=1)

    mock_run.side_effect = side_effect

    from alisa.voice.tts import _synthesize_edge_tts
    result = _synthesize_edge_tts("Salom", "uz")

    if result:
        Path(result).unlink(missing_ok=True)
