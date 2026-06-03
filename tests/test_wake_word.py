"""Tests for wake word detection module."""

import asyncio
import pytest
from unittest.mock import patch, MagicMock, AsyncMock

from alisa.core.config import reset_config, get_config
from alisa.voice.wake_word import WakeWordDetector, detect_wake_word


def test_wake_word_detector_init():
    """WakeWordDetector initializes with config values."""
    reset_config()
    detector = WakeWordDetector()
    assert detector.keyword == "bender"
    assert "bender" in detector.keywords


def test_wake_word_detector_default_method():
    """WakeWordDetector selects best available method."""
    reset_config()
    detector = WakeWordDetector()
    # Should pick local_svm if model exists, otherwise energy_stt
    assert detector._method in ("local_svm", "energy_stt", "porcupine", "oww_custom")


def test_wake_word_detector_energy_stt_method():
    """WakeWordDetector uses energy_stt when configured."""
    reset_config()
    with patch('alisa.voice.wake_word.get_config') as mock_config:
        mock_config.return_value = {
            "wake_word": {
                "method": "energy_stt",
                "keyword": "bender",
                "keywords": ["bender"],
                "confirmation_cooldown_sec": 0.5,
                "energy_gated": {"threshold": 650},
                "porcupine_key": "",
                "porcupine_model": "",
                "oww_model": "",
                "sensitivity": 0.5,
            }
        }
        detector = WakeWordDetector()
        assert detector._method == "energy_stt"


def test_wake_word_detector_cooldown():
    """WakeWordDetector has cooldown attribute."""
    reset_config()
    detector = WakeWordDetector()
    assert hasattr(detector, 'cooldown')
    assert detector.cooldown > 0


def test_wake_word_detector_keywords_list():
    """WakeWordDetector supports multiple keywords."""
    reset_config()
    detector = WakeWordDetector()
    assert isinstance(detector.keywords, list)
    assert len(detector.keywords) >= 1


@pytest.mark.asyncio
async def test_detect_wake_word_creates_detector():
    """detect_wake_word creates a WakeWordDetector and starts listening."""
    callback = AsyncMock()

    with patch.object(WakeWordDetector, 'start_listening', new_callable=AsyncMock) as mock_listen:
        await detect_wake_word(callback)
        mock_listen.assert_called_once_with(callback)


def test_wake_word_stop_listening():
    """stop_listening sets is_listening to False."""
    reset_config()
    detector = WakeWordDetector()
    detector.is_listening = True
    detector.stop_listening()
    assert not detector.is_listening


def test_wake_word_detector_porcupine_fallback():
    """WakeWordDetector falls back when porcupine key is missing."""
    reset_config()
    with patch('alisa.voice.wake_word.get_config') as mock_config:
        mock_config.return_value = {
            "wake_word": {
                "keyword": "bender",
                "keywords": ["bender"],
                "confirmation_cooldown_sec": 0.5,
                "energy_gated": {"threshold": 650},
                "porcupine_key": "",
                "porcupine_model": "",
                "oww_model": "",
                "sensitivity": 0.5,
            }
        }
        with patch('alisa.voice.wake_word._PORCUPINE_AVAILABLE', True):
            detector = WakeWordDetector()
            # No key = can't use porcupine
            assert detector._method != "porcupine"
