#!/bin/bash
# Bender v2 — systemd tomonidan ishga tushiriladi
set -e

PROJECT="/home/baxrom/alisa_ai"
VENV="$PROJECT/.venv"

cd "$PROJECT"

# TTS papkasi
mkdir -p /tmp/bender_tts

# Ollama (agar config da bo'lsa, fon rejimida ishga tushir)
if python3 -c "
import yaml, sys
cfg = yaml.safe_load(open('config.yaml')) or {}
providers = cfg.get('llm', {}).get('providers', [])
has_ollama = any(p.get('name') == 'ollama' for p in providers)
sys.exit(0 if has_ollama else 1)
" 2>/dev/null; then
    if ! pgrep -x ollama > /dev/null 2>&1; then
        echo "[bender] Ollama ishga tushmoqda..."
        ollama serve > /tmp/ollama.log 2>&1 &
        sleep 5
    fi
fi

# Audio volume
USB_SPK=$(python3 -c "
import subprocess, re
out = subprocess.run(['aplay','-l'], capture_output=True, text=True).stdout.lower()
for line in out.splitlines():
    if 'card' in line and ('usb audio device' in line or 'usbaudio' in line):
        m = re.search(r'card (\d+):', line)
        if m: print(f'plughw:{m.group(1)},0'); exit()
print('default')
" 2>/dev/null)
amixer -D "$USB_SPK" sset Master 100% 2>/dev/null || true

export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export PYTHONUNBUFFERED=1

echo "[bender] v2 ishga tushmoqda..."
exec "$VENV/bin/python" "$PROJECT/v2/bender_v2.py"
