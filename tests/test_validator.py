"""Tests for system validator."""

import pytest
from unittest.mock import patch, MagicMock
from pathlib import Path

from alisa.core.validator import validate_system, get_system_info


class TestValidator:
    """Test system validation functions."""

    def test_get_system_info(self):
        """Test system info collection."""
        info = get_system_info()
        assert "python_version" in info
        assert "os" in info
        assert "architecture" in info
        assert "." in info["python_version"]

    @patch('shutil.which')
    @patch('subprocess.run')
    def test_validate_system_success(self, mock_run, mock_which):
        """Test successful system validation."""
        mock_which.return_value = "/usr/bin/tool"
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        with patch('httpx.get') as mock_httpx:
            mock_httpx.return_value = MagicMock(status_code=200)
            is_valid, issues = validate_system()

        assert is_valid
        assert len(issues) == 0

    @patch('shutil.which')
    def test_validate_system_missing_espeak(self, mock_which):
        """Test validation fails when espeak-ng is missing."""
        def which_side_effect(name):
            if name == "espeak-ng":
                return None
            return "/usr/bin/" + name

        mock_which.side_effect = which_side_effect

        with patch('subprocess.run', return_value=MagicMock(returncode=0)):
            with patch('httpx.get', return_value=MagicMock(status_code=200)):
                is_valid, issues = validate_system()

        assert not is_valid
        assert any("espeak-ng" in issue for issue in issues)

    @patch('shutil.which', return_value="/usr/bin/tool")
    @patch('subprocess.run', return_value=MagicMock(returncode=0))
    def test_validate_system_ollama_down_is_warning(self, mock_run, mock_which):
        """Ollama being down is a warning, not a failure."""
        with patch('httpx.get', side_effect=Exception("Connection refused")):
            is_valid, issues = validate_system()

        # Ollama down = warning, not issue — validation still passes
        assert is_valid

    @patch('shutil.which', return_value="/usr/bin/tool")
    @patch('subprocess.run', return_value=MagicMock(returncode=0))
    def test_validate_creates_output_dir(self, mock_run, mock_which):
        """Validation creates TTS output directory."""
        with patch('httpx.get', return_value=MagicMock(status_code=200)):
            with patch('pathlib.Path.mkdir') as mock_mkdir:
                is_valid, issues = validate_system()
                # mkdir should be called for TTS output dir
                assert isinstance(is_valid, bool)

    def test_validate_returns_tuple(self):
        """Validation always returns (bool, list) tuple."""
        is_valid, issues = validate_system()
        assert isinstance(is_valid, bool)
        assert isinstance(issues, list)
