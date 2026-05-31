#!/bin/bash
# OpenWakeWord custom "bender" model o'qitish
# Google Colab yoki local (Pi 5 da sekin)
set -e
cd /home/baxrom/alisa_ai

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
RED='\033[0;31m'
NC='\033[0m'

SAMPLES_DIR="wake_models/bender_samples"
MODEL_OUT="wake_models/bender.onnx"

echo ""
echo -e "${CYAN}╔═══════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║      Bender Wake Word — Model O'qitish        ║${NC}"
echo -e "${CYAN}╚═══════════════════════════════════════════════╝${NC}"
echo ""

COUNT=$(ls "$SAMPLES_DIR"/*.wav 2>/dev/null | wc -l)
echo -e "  Samplelar: ${GREEN}$COUNT ta${NC}"

if [ "$COUNT" -lt 50 ]; then
    echo -e "${RED}✗ Kamida 50 ta sample kerak. Hozir: $COUNT${NC}"
    echo "  ./collect_bender.sh ni ishga tushiring"
    exit 1
fi

echo ""
echo -e "${YELLOW}O'qitish usulini tanlang:${NC}"
echo "  1) Google Colab (tavsiya — bepul GPU, 10 daqiqa)"
echo "  2) Local Pi 5 da (sekin — 30-60 daqiqa)"
echo ""
read -r -p "Tanlov (1/2): " CHOICE

if [ "$CHOICE" = "1" ]; then
    echo ""
    echo -e "${CYAN}Google Colab orqali o'qitish:${NC}"
    echo ""
    echo "  1. Samplelarni zip qiling:"
    echo -e "     ${GREEN}zip -r /tmp/bender_samples.zip wake_models/bender_samples/${NC}"
    echo ""
    echo "  2. Colab notebook oching:"
    echo "     https://colab.research.google.com/github/dscripka/openWakeWord/blob/main/notebooks/automatic_model_training.ipynb"
    echo ""
    echo "  3. Zip faylni yuklang, 'bender' nomini kiriting, Run All"
    echo ""
    echo "  4. Tayyor .onnx faylni yuklab:"
    echo -e "     ${GREEN}wake_models/bender.onnx${NC} ga saqlang"
    echo ""
    echo "  5. Keyin testlash:"
    echo -e "     ${GREEN}./test_wake_word.sh${NC}"
    echo ""
    # Zip yaratish
    echo -e "${YELLOW}Zip yaratmoqda...${NC}"
    zip -r /tmp/bender_samples.zip wake_models/bender_samples/ -q
    echo -e "${GREEN}✓ /tmp/bender_samples.zip tayyor — Colab ga yuklang${NC}"

elif [ "$CHOICE" = "2" ]; then
    echo ""
    echo -e "${YELLOW}Local o'qitish boshlanmoqda...${NC}"
    source .venv/bin/activate

    python3 - <<'PYEOF'
import os, sys, glob, numpy as np, wave
from pathlib import Path

samples_dir = Path("wake_models/bender_samples")
model_out = Path("wake_models/bender.onnx")

# OpenWakeWord import
try:
    from openwakeword import train
    print("openWakeWord train moduli topildi")
except ImportError:
    print("openWakeWord train moduli topilmadi.")
    print("Pip bilan o'rnatib ko'ring: pip install openwakeword[train]")
    sys.exit(1)

# Sample fayllarni yuklash
wav_files = sorted(glob.glob(str(samples_dir / "*.wav")))
print(f"Samplelar: {len(wav_files)} ta")

# Audio ma'lumotlarni yig'ish
audio_data = []
for wf_path in wav_files:
    try:
        with wave.open(wf_path) as wf:
            frames = wf.readframes(wf.getnframes())
            audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            audio_data.append(audio)
    except Exception as e:
        print(f"  Skip: {wf_path} — {e}")

print(f"Yuklandi: {len(audio_data)} ta audio")
print("O'qitish boshlanmoqda (30-60 daqiqa)...")

# Train
try:
    train.train_model(
        positive_samples=audio_data,
        model_name="bender",
        output_dir="wake_models",
        n_epochs=20,
    )
    print(f"✓ Model saqlandi: wake_models/bender.onnx")
except AttributeError:
    print("openWakeWord versiyasi train API ni qo'llab-quvvatlamaydi.")
    print("Colab usulini ishlating (tanlov 1)")
PYEOF

else
    echo "Noto'g'ri tanlov"
    exit 1
fi

echo ""
if [ -f "$MODEL_OUT" ]; then
    echo -e "${GREEN}✓ Model tayyor: $MODEL_OUT${NC}"
    echo ""
    echo -e "Sinash uchun:"
    echo -e "  ${CYAN}source .venv/bin/activate && python3 -c \"${NC}"
    echo -e "  ${CYAN}from openwakeword.model import Model${NC}"
    echo -e "  ${CYAN}m = Model(wakeword_model_paths=['wake_models/bender.onnx'])${NC}"
    echo -e "  ${CYAN}print('Model OK:', list(m.models.keys()))\"${NC}"
    echo ""
    echo -e "${GREEN}Keyin Bender ni qayta ishga tushiring:${NC}"
    echo -e "  ${CYAN}systemctl --user restart alisa${NC}"
fi
