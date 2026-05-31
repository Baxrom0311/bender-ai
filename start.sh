#!/bin/bash
# Bender Voice Assistant — ishga tushirish skripti
set -e
cd /home/baxrom/alisa_ai

VENV="/home/baxrom/alisa_ai/.venv"
PROJECT="/home/baxrom/alisa_ai"
LOG="/tmp/bender.log"

echo "[$(date '+%H:%M:%S')] Bender ishga tushmoqda..."

# --- 1. USB audio qurilmalar tekshirish ---
USB_SPK=$(python3 -c "
import subprocess, re
out = subprocess.run(['aplay','-l'], capture_output=True, text=True).stdout.lower()
for line in out.splitlines():
    if 'card' in line and ('usb audio device' in line or 'usbaudio' in line):
        m = re.search(r'card (\d+):', line)
        if m: print(f'plughw:{m.group(1)},0'); exit()
print('default')
" 2>/dev/null)
echo "[$(date '+%H:%M:%S')] Audio: speaker=$USB_SPK"
# USB speaker volume max
amixer -D "$USB_SPK" sset Master 100% 2>/dev/null || true

# --- 2. Ollama (faqat config da ollama provider bo'lsa) ---
if python3 -c "
import yaml, sys
cfg = yaml.safe_load(open('config.yaml')) or {}
providers = cfg.get('llm', {}).get('providers', [])
has_ollama = any(p.get('name') == 'ollama' for p in providers)
sys.exit(0 if has_ollama else 1)
" 2>/dev/null; then
    if ! pgrep -x ollama > /dev/null 2>&1; then
        echo "[$(date '+%H:%M:%S')] Ollama serverni ishga tushirmoqda..."
        nohup ollama serve > /tmp/ollama.log 2>&1 &
        for i in $(seq 1 15); do
            sleep 1
            if curl -s http://localhost:11434/api/tags > /dev/null 2>&1; then
                echo "[$(date '+%H:%M:%S')] Ollama tayyor!"
                break
            fi
        done
    else
        echo "[$(date '+%H:%M:%S')] Ollama allaqachon ishlayapti."
    fi
    # Model borligini tekshir
    OLLAMA_MODEL=$(python3 -c "
import yaml
cfg = yaml.safe_load(open('config.yaml')) or {}
for p in cfg.get('llm',{}).get('providers',[]):
    if p.get('name') == 'ollama':
        print(p.get('model','qwen2.5:3b')); break
" 2>/dev/null || echo "qwen2.5:3b")
    if ! ollama list 2>/dev/null | grep -q "$OLLAMA_MODEL"; then
        echo "[$(date '+%H:%M:%S')] $OLLAMA_MODEL yuklanmoqda..."
        ollama pull "$OLLAMA_MODEL"
    fi
    # Modelni RAM ga yuklash (birinchi javob tez bo'lsin)
    echo "[$(date '+%H:%M:%S')] Ollama model RAM ga yuklanmoqda..."
    curl -s -X POST http://localhost:11434/api/generate \
        -d "{\"model\":\"$OLLAMA_MODEL\",\"prompt\":\"hi\",\"stream\":false,\"keep_alive\":\"30m\"}" \
        > /dev/null 2>&1 &
else
    echo "[$(date '+%H:%M:%S')] Ollama provider yo'q, skip."
fi

# --- 3. TTS papkasini yaratish ---
mkdir -p /tmp/bender_tts

# --- 4. Shovqin profili (yo'q bo'lsa yaratish, input qurilmasini auto-detect) ---
if [ ! -f "$PROJECT/noise.prof" ]; then
    echo "[$(date '+%H:%M:%S')] Shovqin profili yaratilmoqda (2 soniya jim turing)..."
    sleep 1
    # Input qurilmasini config dan o'qish, yo'q bo'lsa arecord -l dan topish
    INPUT_DEV=$(python3 -c "
import yaml, subprocess, re, sys
cfg = yaml.safe_load(open('config.yaml')) or {}
dev = cfg.get('audio', {}).get('input_device_name', '')
if dev:
    print(dev); sys.exit()
out = subprocess.run(['arecord','-l'], capture_output=True, text=True).stdout.lower()
for line in out.splitlines():
    if 'card' in line and any(x in line for x in ['uac','usb','usbaudio']):
        m = re.search(r'card (\d+):', line)
        if m: print(f'plughw:{m.group(1)},0'); sys.exit()
print('default')
" 2>/dev/null || echo "default")
    arecord -D "$INPUT_DEV" -f S16_LE -r 16000 -c 1 -d 2 /tmp/noise_cal.wav 2>/dev/null && \
    sox /tmp/noise_cal.wav -n noiseprof "$PROJECT/noise.prof" 2>/dev/null && \
    rm -f /tmp/noise_cal.wav && \
    echo "[$(date '+%H:%M:%S')] Shovqin profili saqlandi ($INPUT_DEV)"
fi

# --- 5. Bender ni ishga tushir ---
echo "[$(date '+%H:%M:%S')] Bender ishga tushmoqda..."
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export PYTHONUNBUFFERED=1
source "$VENV/bin/activate"
cd "$PROJECT"
exec python main.py --mode voice --log-level INFO
