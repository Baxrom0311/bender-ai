#!/bin/bash
# "Bender" wake word uchun ovoz yig'ish
# Ishlatish: ./collect_bender.sh
set -e
cd /home/baxrom/alisa_ai

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

SAMPLES_DIR="wake_models/bender_samples"
TARGET=150
mkdir -p "$SAMPLES_DIR"

# Hozir nechta sample bor
COUNT=$(ls "$SAMPLES_DIR"/*.wav 2>/dev/null | wc -l)

# Input qurilmasi
INPUT_DEV=$(python3 -c "
import yaml, subprocess, re, sys
cfg = yaml.safe_load(open('config.yaml')) or {}
dev = cfg.get('audio', {}).get('input_device_name', '')
if dev: print(dev); sys.exit()
out = subprocess.run(['arecord','-l'], capture_output=True, text=True).stdout.lower()
for line in out.splitlines():
    if 'card' in line and any(x in line for x in ['uac','usb','usbaudio']):
        m = re.search(r'card (\d+):', line)
        if m: print(f'plughw:{m.group(1)},0'); sys.exit()
print('default')
" 2>/dev/null || echo "default")

echo ""
echo -e "${CYAN}╔═══════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║      Bender Wake Word — Ovoz Yig'ish          ║${NC}"
echo -e "${CYAN}╚═══════════════════════════════════════════════╝${NC}"
echo ""
echo -e "  Mikrofon: ${GREEN}$INPUT_DEV${NC}"
echo -e "  Maqsad:   ${GREEN}$TARGET ta recording${NC}"
echo -e "  Hozir:    ${GREEN}$COUNT ta tayyor${NC}"
echo ""
echo -e "${YELLOW}Ko'rsatma:${NC}"
echo "  • Har safar ENTER bosing"
echo "  • Tabiiy tovushda 'Bender' deng (2m uzoqlikda)"
echo "  • Turli ohang, tezlik, balandlikda ayting"
echo "  • Orqali shovqin bo'lsa ham yaxshi — real holat"
echo ""

if [ "$COUNT" -ge "$TARGET" ]; then
    echo -e "${GREEN}✓ Yetarli sample bor ($COUNT/$TARGET). Model o'qitishga tayyor!${NC}"
    echo "  Keyingi qadam: ./train_bender.sh"
    exit 0
fi

echo "Boshlash uchun ENTER bosing (q + ENTER — to'xtatish)..."
read -r START
[ "$START" = "q" ] && exit 0

i=$COUNT
while [ "$i" -lt "$TARGET" ]; do
    REMAINING=$((TARGET - i))
    echo -ne "\r  [${i}/${TARGET}] ${REMAINING} ta qoldi — ENTER = yozish, q = to'xtatish: "
    read -r INPUT
    [ "$INPUT" = "q" ] && break

    FNAME="$SAMPLES_DIR/bender_$(printf '%04d' $i).wav"

    # 1.5 soniya yozib olish (beep bilan)
    aplay -q /dev/null 2>/dev/null || true
    arecord -D "$INPUT_DEV" -f S16_LE -r 16000 -c 1 -d 2 "$FNAME" -q 2>/dev/null

    # RMS tekshirish — bo'sh bo'lsa olib tashlash
    RMS=$(python3 -c "
import wave, numpy as np, sys
try:
    with wave.open('$FNAME') as w:
        d = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)
    print(int(np.sqrt(np.mean(d**2))))
except:
    print(0)
" 2>/dev/null)

    if [ "${RMS:-0}" -lt 200 ]; then
        echo -e "  ${YELLOW}⚠ Ovoz juda past ($RMS RMS) — qayta ayting${NC}"
        rm -f "$FNAME"
    else
        i=$((i + 1))
        echo -e "  ${GREEN}✓ $i — OK (RMS: $RMS)${NC}"
    fi
done

FINAL=$(ls "$SAMPLES_DIR"/*.wav 2>/dev/null | wc -l)
echo ""
echo -e "${GREEN}Jami: $FINAL ta recording saqlandi${NC}"

if [ "$FINAL" -ge "$TARGET" ]; then
    echo ""
    echo -e "${GREEN}✓ Yetarli! Model o'qitishga tayyor.${NC}"
    echo -e "  Keyingi qadam: ${CYAN}./train_bender.sh${NC}"
else
    echo -e "${YELLOW}  Hali ${TARGET} ga yetmadi ($FINAL/$TARGET). Keyinroq davom eting.${NC}"
fi
