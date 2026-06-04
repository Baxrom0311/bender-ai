"""
Knopka test skripti
===================
Ishlatish:
  .venv/bin/python v2/test_button.py

GPIO17 (pin 11) → knopka → GND (pin 9)
Bosing → "● BOSILDI", qo'ying → "○ qo'yildi"
Ctrl+C → chiqish
"""
import sys, time

if "/usr/lib/python3/dist-packages" not in sys.path:
    sys.path.insert(0, "/usr/lib/python3/dist-packages")

try:
    from gpiozero import Button
except ImportError:
    print("XATO: gpiozero topilmadi")
    sys.exit(1)

PIN = 17
btn = Button(PIN, pull_up=True, bounce_time=0.05)

print(f"GPIO {PIN} tayyor. Knopkani bosing... (Ctrl+C = chiqish)\n")

count = 0
try:
    while True:
        btn.wait_for_press()
        count += 1
        print(f"  ● BOSILDI  (#{count})", flush=True)
        btn.wait_for_release()
        print(f"  ○ qo'yildi", flush=True)
except KeyboardInterrupt:
    print(f"\nJami {count} marta bosildi. Xayr!")
