#!/usr/bin/env python3
"""
Bender audio monitor — interaksiyalar vaqtida yozilgan audioni real-time ko'rsatadi.

Ishlatish:
  python scripts/audio_monitor.py           # faqat ko'rsatish
  python scripts/audio_monitor.py --play    # avto-chalish
  python scripts/audio_monitor.py --list    # ro'yxat
"""
import sys, time, subprocess, wave, numpy as np
from pathlib import Path

AUDIO_DIR = Path("/tmp/bender_audio")

def rms_bar(rms, width=30):
    level = min(int(rms / 100), width)
    return "█" * level + "░" * (width - level) + f" {rms:.0f}"

def show_file(wav_path):
    try:
        with wave.open(str(wav_path)) as w:
            frames = w.readframes(w.getnframes())
            dur = w.getnframes() / w.getframerate()
        s = np.frombuffer(frames, np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(s**2)))
        print(f"\n  📁 {wav_path.name}  ({dur:.1f}s)")
        print(f"  {rms_bar(rms)}")
    except Exception as e:
        print(f"  ⚠ {wav_path.name}: {e}")

def play_file(wav_path):
    subprocess.run(["aplay", "-D", "pulse", str(wav_path)], capture_output=True)

def list_recordings():
    AUDIO_DIR.mkdir(exist_ok=True)
    files = sorted(AUDIO_DIR.glob("*.wav"))
    if not files:
        print("Hozircha hech qanday yozuv yo'q.")
        print("Assistant dan so'rov bering, u yozib saqlanadi.")
        return
    print(f"\nYozuvlar ({len(files)} ta):")
    for f in files:
        show_file(f)

if "--list" in sys.argv:
    list_recordings()
    sys.exit(0)

auto_play = "--play" in sys.argv
AUDIO_DIR.mkdir(exist_ok=True)

print("🎙 Bender Audio Monitor")
print("  Har yangi interaksiya yozilganda ko'rsatiladi")
print("  Ctrl+C — to'xtatish\n")

if auto_play:
    print("  ▶ Auto-chalish: YOQILGAN\n")

seen = set(AUDIO_DIR.glob("*.wav"))
print(f"Monitoring: {AUDIO_DIR}")
print("─" * 50)

try:
    while True:
        current = set(AUDIO_DIR.glob("*.wav"))
        new_files = current - seen
        for f in sorted(new_files):
            show_file(f)
            if auto_play:
                print("  ▶ Chalinyapdi...")
                play_file(f)
            seen.add(f)
        time.sleep(0.5)
except KeyboardInterrupt:
    print("\nTo'xtatildi.")
