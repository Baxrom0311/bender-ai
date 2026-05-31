# Main Orchestrator Usage

The main orchestrator (`main.py`) provides a unified entry point for running all Alisa modes.

## Usage

```bash
# Run all modes (default)
./main.py

# Run specific mode
./main.py --mode voice      # Voice assistant only
./main.py --mode reception  # Reception mode only

# Set log level
./main.py --log-level DEBUG
```

## Environment Variables


## Modes

1. **Voice Mode**: Wake word detection → STT → LLM → TTS

When running all modes together, they work in coordination:
- All modes share the same AI assistant for consistent responses
- Graceful shutdown handles all components properly

## Integration

The orchestrator handles:
- Starting/stopping all components
- Inter-component communication (notifications)
- Error handling and recovery
- Graceful shutdown on SIGINT
