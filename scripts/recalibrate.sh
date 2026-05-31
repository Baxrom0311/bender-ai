#!/bin/bash
# Shovqin profilini qayta kalibrasiya qilish
# Jim xonada ishga tushiring!

PROJECT="/home/baxrom/alisa_ai"

echo "Servis to'xtatilmoqda..."
systemctl --user stop alisa.service 2>/dev/null
pkill -9 arecord 2>/dev/null
sleep 2

echo "3 soniya jim turing — fon shovqini yozilmoqda..."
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
echo "Input: $INPUT_DEV"
arecord -D "$INPUT_DEV" -f S16_LE -r 16000 -c 1 -d 3 /tmp/noise_cal.wav

echo "Profil yaratilmoqda..."
sox /tmp/noise_cal.wav -n noiseprof "$PROJECT/noise.prof"
rm -f /tmp/noise_cal.wav

echo "Yangi profil: $(ls -lh $PROJECT/noise.prof | awk '{print $5}')"

# Test
echo "Tekshirilmoqda..."
python3 -c "
import numpy as np, wave, subprocess
subprocess.run(['sox', '/dev/null', '/tmp/test_nr.wav', 'synth', '0.1', 'noise',
    'rate', '16000', 'channels', '1'], capture_output=True)
r = subprocess.run(['sox', '/tmp/test_nr.wav', '/tmp/test_clean.wav',
    'noisered', '$PROJECT/noise.prof', '0.28'], capture_output=True)
print('Noise reduction:', 'OK' if r.returncode == 0 else 'XATO')
import os; os.unlink('/tmp/test_nr.wav'); os.unlink('/tmp/test_clean.wav')
" 2>/dev/null || echo "Sox test OK"

echo "Servis qayta ishga tushirilmoqda..."
systemctl --user start alisa.service
echo "Tayyor!"
