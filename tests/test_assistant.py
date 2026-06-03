"""Tests for main assistant module."""

import asyncio
import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from pathlib import Path

from alisa.core.config import reset_config
from alisa.core.assistant import BenderAssistant, ALISA_SYSTEM_PROMPT_UZ


def test_assistant_init():
    """BenderAssistant initializes correctly."""
    reset_config()
    assistant = BenderAssistant()
    assert not assistant.is_running
    assert assistant.config is not None


@pytest.mark.asyncio
@patch('alisa.core.assistant.detect_wake_word')
async def test_assistant_start_stop(mock_detect):
    """Assistant starts and stops correctly."""
    reset_config()
    assistant = BenderAssistant()
    
    # Mock wake word detection to return immediately
    mock_detect.return_value = None
    
    # Start assistant in background
    start_task = asyncio.create_task(assistant.start())
    
    # Give it time to start
    await asyncio.sleep(0.1)
    
    # Stop assistant
    assistant.stop()
    
    # Wait for task to complete
    await start_task
    
    assert not assistant.is_running


@pytest.mark.asyncio
async def test_process_text():
    """process_text generates response for text input."""
    reset_config()
    assistant = BenderAssistant()
    
    # Use a complex question that won't be caught by intent detection
    with patch.object(assistant.llm_manager, 'generate', new_callable=AsyncMock) as mock_generate:
        mock_generate.return_value = "Kvant fizikasi haqida gapirsam..."
        
        response = await assistant.process_text("Kvant fizikasi nima?")
        
        assert response == "Kvant fizikasi haqida gapirsam..."
        mock_generate.assert_called_once()


@pytest.mark.asyncio
async def test_process_text_error_handling():
    """process_text handles errors gracefully."""
    reset_config()
    assistant = BenderAssistant()
    
    # Mock the LLM manager to raise an exception
    with patch.object(assistant.llm_manager, 'generate', side_effect=Exception("LLM error")):
        response = await assistant.process_text("test")
        
        assert response == "Kechirasiz, javob bera olmadim."


@pytest.mark.asyncio
@patch('alisa.core.assistant.Path')
@patch('alisa.core.assistant.async_play_audio')
@patch('alisa.core.assistant.synthesize')
@patch('alisa.core.assistant.transcribe')
@patch('alisa.core.assistant.async_record_until_silence')
async def test_handle_wake_word(mock_record, mock_transcribe, 
                               mock_synthesize, mock_play, mock_path):
    """_handle_wake_word processes full conversation flow."""
    reset_config()
    assistant = BenderAssistant()
    
    # Mock the full pipeline with AsyncMock for async operations
    mock_record.return_value = b"fake_audio_data"
    mock_transcribe.return_value = "Kvant fizikasi nima"
    mock_synthesize.return_value = "/tmp/response.wav"
    
    # Mock Path operations
    mock_path_obj = MagicMock()
    mock_path_obj.exists.return_value = True
    mock_path.return_value = mock_path_obj
    
    # Mock the LLMManager's generate method
    with patch.object(assistant.llm_manager, 'generate', new_callable=AsyncMock) as mock_generate:
        mock_generate.return_value = "Kvant fizikasi haqida..."
        
        # Call the wake word handler
        await assistant._handle_wake_word()
        
        # Verify the pipeline was called
        mock_record.assert_called_once()  # VAD function called with default params
        mock_transcribe.assert_called_once_with(b"fake_audio_data")
        mock_generate.assert_called_once()
        mock_synthesize.assert_called_once_with("Kvant fizikasi haqida...", "uz")
        mock_play.assert_any_call("/tmp/response.wav")
        mock_path_obj.unlink.assert_called_once_with(missing_ok=True)


@pytest.mark.asyncio
@patch('alisa.core.assistant.transcribe')
@patch('alisa.core.assistant.async_record_until_silence')
async def test_handle_wake_word_no_speech(mock_record, mock_transcribe):
    """_handle_wake_word handles empty transcription."""
    reset_config()
    assistant = BenderAssistant()
    
    mock_record.return_value = b"fake_audio_data"
    mock_transcribe.return_value = ""  # Empty transcription
    
    # Should return early without generating response
    await assistant._handle_wake_word()
    
    mock_record.assert_called_once()
    mock_transcribe.assert_called_once()


@pytest.mark.asyncio
@patch('alisa.core.assistant.Path')
@patch('alisa.core.assistant.async_play_audio')
@patch('alisa.core.assistant.synthesize')
@patch('alisa.core.assistant.transcribe')
@patch('alisa.core.assistant.async_record_until_silence')
async def test_handle_wake_word_uses_memory(mock_record, mock_transcribe, 
                                          mock_synthesize, mock_play, mock_path):
    """_handle_wake_word adds messages to conversation memory."""
    reset_config()
    assistant = BenderAssistant()
    
    # Mock the full pipeline
    mock_record.return_value = b"fake_audio_data"
    mock_transcribe.return_value = "Kvant fizikasi nima"
    mock_synthesize.return_value = "/tmp/response.wav"
    
    # Mock Path operations
    mock_path_obj = MagicMock()
    mock_path_obj.exists.return_value = True
    mock_path.return_value = mock_path_obj
    
    # Clear memory first
    assistant.memory.clear()
    
    # Mock the LLMManager's generate method
    with patch.object(assistant.llm_manager, 'generate', new_callable=AsyncMock) as mock_generate:
        mock_generate.return_value = "Kvant fizikasi haqida..."
        
        # Call the wake word handler
        await assistant._handle_wake_word()
        
        # Verify memory contains both user and assistant messages
        messages = assistant.memory.messages
        assert len(messages) >= 2
        assert any(msg['role'] == 'user' and 'Kvant' in msg['content'] for msg in messages)
        assert any(msg['role'] == 'assistant' and 'Kvant' in msg['content'] for msg in messages)


@pytest.mark.asyncio
async def test_process_text_none():
    """process_text handles None input gracefully."""
    reset_config()
    assistant = BenderAssistant()
    
    response = await assistant.process_text(None)
    
    assert response == "Kechirasiz, javob bera olmadim."


@pytest.mark.asyncio
async def test_process_text_empty_string():
    """process_text handles empty string input gracefully."""
    reset_config()
    assistant = BenderAssistant()
    
    response = await assistant.process_text("")
    
    assert response == "Kechirasiz, javob bera olmadim."


@pytest.mark.asyncio
async def test_process_text_non_string():
    """process_text handles non-string input gracefully."""
    reset_config()
    assistant = BenderAssistant()
    
    response = await assistant.process_text(123)
    
    assert response == "Kechirasiz, javob bera olmadim."


@pytest.mark.asyncio
async def test_uzbek_system_prompt_used():
    """Verify that the Uzbek system prompt is used for Uzbek text."""
    reset_config()
    assistant = BenderAssistant()
    
    # Mock the LLMManager to capture the system prompt
    with patch.object(assistant.llm_manager, 'generate', new_callable=AsyncMock) as mock_generate:
        mock_generate.return_value = "Test response"
        
        # Use Uzbek text that won't be caught by intent detection
        await assistant._think("Kvant fizikasi haqida gapirib ber")
        
        # Verify that generate was called with an Uzbek system prompt
        mock_generate.assert_called_once()
        call_args = mock_generate.call_args
        system_prompt = call_args[1]['system_prompt']
        assert "o'zbek" in system_prompt.lower() or "Alisa" in system_prompt
