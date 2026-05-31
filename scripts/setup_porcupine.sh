#!/bin/bash
# Porcupine wake word sozlash yordamchisi
set -e
cd /home/baxrom/alisa_ai

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║         Porcupine Wake Word Sozlash                  ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

# --- 1. Hozirgi holat ---
CURRENT_KEY=$(python3 -c "
import yaml
cfg = yaml.safe_load(open('config.yaml')) or {}
print(cfg.get('wake_word', {}).get('porcupine_key', ''))
" 2>/dev/null)

CURRENT_MODEL=$(python3 -c "
import yaml
cfg = yaml.safe_load(open('config.yaml')) or {}
print(cfg.get('wake_word', {}).get('porcupine_model', ''))
" 2>/dev/null)

MODEL_EXISTS=false
if [ -f "$CURRENT_MODEL" ]; then
    MODEL_EXISTS=true
fi

echo "Hozirgi holat:"
if [ -n "$CURRENT_KEY" ]; then
    echo -e "  AccessKey: ${GREEN}✓ kiritilgan${NC}"
else
    echo -e "  AccessKey: ${RED}✗ kiritilmagan${NC}"
fi

if $MODEL_EXISTS; then
    echo -e "  Model (.ppn): ${GREEN}✓ mavjud ($CURRENT_MODEL)${NC}"
else
    echo -e "  Model (.ppn): ${RED}✗ topilmadi ($CURRENT_MODEL)${NC}"
fi
echo ""

# --- 2. Yo'riqnoma ---
if [ -z "$CURRENT_KEY" ] || ! $MODEL_EXISTS; then
    echo -e "${YELLOW}SOZLASH QADAMLARI:${NC}"
    echo ""
    echo "  1. Brauzerda oching:"
    echo "     https://console.picovoice.ai"
    echo ""
    echo "  2. Ro'yxatdan o'ting (bepul) → AccessKey ko'ring"
    echo "     (Asosiy sahifada 'AccessKey' bo'limi)"
    echo ""
    echo "  3. Wake Word yarating:"
    echo "     Console → 'Wake Word' → '+ New Wake Word'"
    echo "     • Name: Alisa"
    echo "     • Platform: Raspberry Pi"
    echo "     → 'Train' tugmasini bosing → yuklang (.ppn fayl)"
    echo ""
    echo "  4. .ppn faylni bu yerga ko'chiring:"
    echo "     /home/baxrom/alisa_ai/wake_models/"
    echo ""
fi

# --- 3. AccessKey kiritish ---
if [ -z "$CURRENT_KEY" ]; then
    echo -e "${YELLOW}AccessKey ni kiriting (yoki Enter — keyinroq):${NC}"
    read -r NEW_KEY
    if [ -n "$NEW_KEY" ]; then
        python3 -c "
import yaml, re
with open('config.yaml') as f:
    content = f.read()
content = re.sub(r'porcupine_key: \".*?\"', 'porcupine_key: \"$NEW_KEY\"', content)
with open('config.yaml', 'w') as f:
    f.write(content)
print('AccessKey saqlandi.')
"
        echo -e "${GREEN}✓ AccessKey config.yaml ga saqlandi${NC}"
    fi
fi

# --- 4. .ppn fayl tekshirish ---
mkdir -p wake_models

PPN_FILES=$(ls wake_models/*.ppn 2>/dev/null | head -3)
if [ -n "$PPN_FILES" ]; then
    echo ""
    echo "wake_models/ papkasidagi modellar:"
    for f in $PPN_FILES; do
        echo "  $f"
    done

    # Birinchi .ppn ni avtomatik sozla
    FIRST_PPN=$(ls wake_models/*.ppn 2>/dev/null | head -1)
    if [ -n "$FIRST_PPN" ] && [ "$FIRST_PPN" != "$CURRENT_MODEL" ]; then
        echo ""
        echo -e "  ${YELLOW}$FIRST_PPN ni ishlatishni xohlaysizmi? (y/n):${NC}"
        read -r CONFIRM
        if [ "$CONFIRM" = "y" ] || [ "$CONFIRM" = "Y" ]; then
            python3 -c "
import yaml, re
with open('config.yaml') as f:
    content = f.read()
content = re.sub(r'porcupine_model: \".*?\"', 'porcupine_model: \"$FIRST_PPN\"', content)
with open('config.yaml', 'w') as f:
    f.write(content)
print('Model yo\'li saqlandi.')
"
            echo -e "${GREEN}✓ Model saqlandi: $FIRST_PPN${NC}"
        fi
    fi
fi

# --- 5. Test ---
echo ""
echo "Porcupine test qilish..."
source .venv/bin/activate
python3 -c "
import yaml
cfg = yaml.safe_load(open('config.yaml')) or {}
ww = cfg.get('wake_word', {})
key = ww.get('porcupine_key', '')
model = ww.get('porcupine_model', '')

import pathlib

if not key:
    print('  ✗ AccessKey yo\'q — energy_stt ishlatiladi')
elif not pathlib.Path(model).exists():
    print(f'  ✗ Model fayl topilmadi: {model}')
    print('  → energy_stt ishlatiladi')
else:
    try:
        import pvporcupine
        p = pvporcupine.create(access_key=key, keyword_paths=[model])
        print(f'  ✓ Porcupine tayyor! Frame: {p.frame_length} samples, Rate: {p.sample_rate}Hz')
        p.delete()
    except Exception as e:
        print(f'  ✗ Xato: {e}')
" 2>/dev/null

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "Keyingi qadam: Alisa ni qayta ishga tushiring"
echo "  systemctl --user restart alisa"
echo "  yoki: ./start.sh"
echo ""
