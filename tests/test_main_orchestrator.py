"""Tests for main orchestrator."""

import asyncio
import pytest
from unittest.mock import Mock, patch, AsyncMock
from main import BenderOrchestrator


class TestBenderOrchestrator:
    """Test the main orchestrator functionality."""

    def test_orchestrator_initialization(self):
        """Test orchestrator initializes with required components."""
        orchestrator = BenderOrchestrator()
        assert orchestrator.assistant is not None
        assert orchestrator.reception_greeter is None
        assert orchestrator.running_tasks == []

    def test_single_assistant_instance(self):
        """Test that exactly one assistant instance exists."""
        orchestrator = BenderOrchestrator()
        assert orchestrator.assistant is not None
        original_assistant = orchestrator.assistant
        # Same instance on repeated access
        assert orchestrator.assistant is original_assistant

    @pytest.mark.asyncio
    async def test_voice_mode_start(self):
        """Test voice mode starts correctly."""
        orchestrator = BenderOrchestrator()
        with patch.object(orchestrator.assistant, 'start', new_callable=AsyncMock) as mock_start:
            mock_start.return_value = None
            task = await orchestrator.start_voice_mode()
            assert task is not None
            assert len(orchestrator.running_tasks) == 1

    @pytest.mark.asyncio
    async def test_reception_mode_start(self):
        """Test reception mode starts correctly."""
        orchestrator = BenderOrchestrator()
        with patch('alisa.reception.greeter.ReceptionGreeter.start_reception_mode', new_callable=AsyncMock) as mock_start:
            mock_start.return_value = None
            task = await orchestrator.start_reception_mode()
            assert task is not None
            assert orchestrator.reception_greeter is not None
            assert len(orchestrator.running_tasks) == 1

    @pytest.mark.asyncio
    async def test_shutdown(self):
        """Test graceful shutdown."""
        orchestrator = BenderOrchestrator()
        orchestrator.assistant.stop = Mock()

        mock_greeter = Mock()
        mock_greeter.stop_reception_mode = Mock()
        orchestrator.reception_greeter = mock_greeter

        async def dummy_task():
            await asyncio.sleep(10)

        task = asyncio.create_task(dummy_task())
        orchestrator.running_tasks = [task]

        await orchestrator.shutdown()

        orchestrator.assistant.stop.assert_called_once()
        mock_greeter.stop_reception_mode.assert_called_once()
        assert task.cancelled() or task.done()
