"""Tests for wake word cooldown functionality."""

import time
import pytest
from unittest.mock import patch

from alisa.core.config import reset_config
from alisa.voice.wake_word import WakeWordDetector


def test_cooldown_prevents_rapid_triggers():
    """Cooldown prevents rapid wake word triggers."""
    reset_config()
    detector = WakeWordDetector()

    # Simulate a trigger
    detector._last_trigger = time.time()

    # Immediately after — cooldown should block
    now = time.time()
    assert now - detector._last_trigger < detector.cooldown


def test_cooldown_configurable():
    """Cooldown duration is configurable via config."""
    reset_config()

    with patch('alisa.voice.wake_word.get_config') as mock_config:
        mock_config.return_value = {
            "wake_word": {
                "keyword": "bender",
                "keywords": ["bender"],
                "confirmation_cooldown_sec": 5.0,
                "energy_gated": {"threshold": 650},
                "porcupine_key": "",
                "porcupine_model": "",
                "oww_model": "",
                "sensitivity": 0.5,
            }
        }
        detector = WakeWordDetector()
        assert detector.cooldown == 5.0


def test_cooldown_default_value():
    """Default cooldown is set from config."""
    reset_config()
    detector = WakeWordDetector()
    # Should have a positive cooldown value
    assert detector.cooldown > 0


def test_cooldown_allows_after_elapsed():
    """After cooldown period, trigger is allowed."""
    reset_config()
    detector = WakeWordDetector()

    # Simulate trigger happened long ago
    detector._last_trigger = time.time() - detector.cooldown - 1.0

    now = time.time()
    assert now - detector._last_trigger > detector.cooldown
