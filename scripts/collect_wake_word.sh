#!/bin/bash
# "Alisa" wake word audio namunalari yig'ish skripti
# openWakeWord trenirovkasi uchun

OUTDIR="/home/baxrom/alisa_ai/wake_models/alisa_samples"
mkdir -p "$OUTDIR/positive"
mkdir -p "$OUTDIR/negative"

echo "============================================"
echo "  'Alisa' Wake Word Audio Yig'ish"
echo "============================================"
echo ""
echo "Mikrofonga yaqin (20-30 sm) turing."
echo ""

# Input qurilmasini auto-detect
INPUT_DEV=$(python3 -c "
import yaml, subprocess, re, sys
cfg = yaml.safe_load(open('/home/baxrom/alisa_ai/config.yaml')) or {}
dev = cfg.get('audio', {}).get('input_device_name', '')
if dev: print(dev); sys.exit()
out = subprocess.run(['arecord','-l'], capture_output=True, text=True).stdout.lower()
for line in out.splitlines():
    if 'card' in line and any(x in line for x in ['uac','usb','usbaudio']):
        m = re.search(r'card (\d+):', line)
        if m: print(f'plughw:{m.group(1)},0'); sys.exit()
print('default')
" 2>/dev/null || echo "default")
echo "Mikrofon: $INPUT_DEV"
echo ""

# Ijobiy namunalar — "alisa" deb gapirish
echo "=== IJOBIY namunalar (alisa) ==="
echo "Har gal ENTER bosing va 'Alisa' deng (30 marta kerak)"
echo ""

count=$(ls "$OUTDIR/positive"/*.wav 2>/dev/null | wc -l)
echo "Hozir: $count ta namuna bor"
echo ""

i=$((count + 1))
while [ $i -le 40 ]; do
    read -p "[$i/40] ENTER bosing, keyin 'Alisa' deng... " dummy
    arecord -D "$INPUT_DEV" -f S16_LE -r 16000 -c 1 -d 1.5 \
        "$OUTDIR/positive/alisa_$(printf '%03d' $i).wav" 2>/dev/null

    # RMS tekshirish
    rms=$(python3 -c "
import numpy as np, wave, sys
try:
    with wave.open(sys.argv[1]) as wf:
        d=np.frombuffer(wf.readframes(wf.getnframes()),np.int16).astype(np.float32)
        print(int(np.sqrt(np.mean(d**2))))
except:
    print(0)
" "$OUTDIR/positive/alisa_$(printf '%03d' $i).wav" 2>/dev/null)

    echo "   ✓ Yozildi (RMS: $rms)"
    i=$((i + 1))
done

echo ""
echo "=== SALBIY namunalar (boshqa so'zlar) ==="
echo "Turli xil gaplar gapiring (alisa EMAS)"
echo ""

j=1
for phrase in \
    "Salom, bugun havo yaxshi" \
    "Qanday yordam bera olaman" \
    "Toshkent shahri" \
    "Yangi kun boshlanmoqda" \
    "Rahmat, xayr"; do
    read -p "[$j] ENTER → '$phrase' deng..." dummy
    arecord -D "$INPUT_DEV" -f S16_LE -r 16000 -c 1 -d 2 \
        "$OUTDIR/negative/neg_$(printf '%03d' $j).wav" 2>/dev/null
    echo "   ✓ Yozildi"
    j=$((j + 1))
done

echo ""
echo "============================================"
echo "Tayyor! Namunalar: $OUTDIR"
echo ""
echo "Keyingi qadam: trenirovka qilish"
echo "  python3 ~/alisa_ai/train_wake_word.py"
echo "============================================"
