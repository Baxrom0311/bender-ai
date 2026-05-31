"""Tests for setup/verify_deployment.py"""

import pytest
from unittest.mock import Mock, patch
from pathlib import Path
import sys
import subprocess

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from setup.verify_deployment import (
    run_brief_acceptance_tests,
    check_config_completeness,
    check_llm_manager,
    check_system_prompt
)


class TestDeploymentVerification:
    """Test deployment verification functionality."""
    
    def test_brief_acceptance_tests_success(self):
        """Test brief acceptance tests when they pass."""
        with patch('subprocess.run') as mock_run:
            mock_run.return_value = Mock(
                returncode=0,
                stdout="===== 16 passed in 2.40s =====",
                stderr=""
            )
            
            checks = run_brief_acceptance_tests()
            
            assert len(checks) == 1
            assert checks[0][0] == "✅"
            assert "Brief acceptance tests" in checks[0][1]
    
    def test_brief_acceptance_tests_failure(self):
        """Test brief acceptance tests when they fail."""
        with patch('subprocess.run') as mock_run:
            mock_run.return_value = Mock(
                returncode=1,
                stdout="FAILED tests/test_brief_acceptance.py::test_something",
                stderr=""
            )
            
            checks = run_brief_acceptance_tests()
            
            assert len(checks) >= 1
            assert checks[0][0] == "❌"
            assert "FAILED" in checks[0][1]
    
    def test_brief_acceptance_tests_timeout(self):
        """Test brief acceptance tests timeout handling."""
        with patch('subprocess.run') as mock_run:
            mock_run.side_effect = subprocess.TimeoutExpired("pytest", 60)
            
            checks = run_brief_acceptance_tests()
            
            assert len(checks) == 1
            assert checks[0][0] == "❌"
            assert "Timeout" in checks[0][1]