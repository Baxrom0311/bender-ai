#!/usr/bin/env python3
"""USB mikrofon va Bluetooth mikrofon sifatini solishtirish va tanlash.

Ishlatish:
    python scripts/audio_test.py
    python scripts/audio_test.py --set usb        # USB mic ni saqlash
    python scripts/audio_test.py --set bluetooth   # BT mic ni saqlash
    python scripts/audio_test.py --set auto        # Avtomatik
"""

import argparse
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import yaml

PROJECT = Path(__file__).parent.parent
CONFIG_PATH = PROJECT / "config.yaml"
sys.path.insert(0, str(PROJECT))


# ─── Audio qurilmalarni topish ────────────────────────────────────────────────

def find_usb_mic() -> str:
    try:
        r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5)
        import re
        for line in r.stdout.lower().splitlines():
            if "card" in line and any(x in line for x in ["uac", "usb audio", "usbaudio"]):
                m = re.search(r"card (\d+):", line)
                if m:
                    return f"plughw:{m.group(1)},0"
    except Exception:
        pass
    return ""


def find_bt_source() -> str:
    try:
        r = subprocess.run(["wpctl", "status"], capture_output=True, text=True, timeout=5)
        import re
        for line in r.stdout.splitlines():
            if "capture_internal" in line:
                continue
            m = re.search(r"bluez_input\.[^\s]+", line)
            if m:
                return m.group(0)
    except Exception:
        pass
    return ""


def find_bt_sink() -> str:
    try:
        r = subprocess.run(["wpctl", "status"], capture_output=True, text=True, timeout=5)
        import re
        for line in r.stdout.splitlines():
            m = re.search(r"bluez_output\.[^\s]+", line)
            if m:
                return m.group(0)
    except Exception:
        pass
    return ""


# ─── Yozib olish ─────────────────────────────────────────────────────────────

def record_alsa(device: str, duration: float, out_path: str) -> bool:
    """arecord orqali yozib olish."""
    try:
        r = subprocess.run(
            ["arecord", "-D", device, "-f", "S16_LE", "-r", "16000", "-c", "1",
             "-d", str(int(duration)), out_path],
            capture_output=True, timeout=duration + 10
        )
        return r.returncode == 0 and Path(out_path).stat().st_size > 100
    except Exception as e:
        print(f"  ! arecord xato: {e}")
        return False


def record_pipewire(node: str, duration: float, out_path: str) -> bool:
    """pw-record orqali yozib olish."""
    try:
        proc = subprocess.Popen(
            ["pw-record", "--format", "s16", "--rate", "16000",
             "--channels", "1", "--target", node, out_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        time.sleep(duration)
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        return Path(out_path).exists() and Path(out_path).stat().st_size > 100
    except Exception as e:
        print(f"  ! pw-record xato: {e}")
        return False


# ─── Audio o'lchash ───────────────────────────────────────────────────────────

def measure_wav(path: str) -> dict:
    """WAV fayldan RMS, peak, background noise o'lchash."""
    try:
        with wave.open(path) as wf:
            frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32)

        rms     = float(np.sqrt(np.mean(audio ** 2)))
        peak    = float(np.max(np.abs(audio)))
        # Birinchi 0.5s — background noise
        bg_samples = audio[:int(16000 * 0.5)]
        bg_rms  = float(np.sqrt(np.mean(bg_samples ** 2))) if len(bg_samples) > 0 else 0

        return {
            "rms":      rms,
            "peak":     peak,
            "bg_rms":   bg_rms,
            "snr_db":   20 * np.log10(rms / (bg_rms + 1e-6)) if bg_rms > 0 else 0,
            "clipping": bool(peak > 32000),
        }
    except Exception:
        return {"rms": 0, "peak": 0, "bg_rms": 0, "snr_db": 0, "clipping": False}


def score_mic(m: dict) -> float:
    """Mikrofon sifatini 0-100 ball bilan baholash."""
    score = 50.0
    # Yuqori RMS yaxshi (ovoz kuchli)
    if m["rms"] > 1000:
        score += 20
    elif m["rms"] > 500:
        score += 10
    # Past background noise yaxshi
    if m["bg_rms"] < 200:
        score += 20
    elif m["bg_rms"] < 500:
        score += 10
    # Yaxshi SNR
    if m["snr_db"] > 20:
        score += 10
    # Clipping yomon
    if m["clipping"]:
        score -= 20
    return min(100, max(0, score))


# ─── Playback ────────────────────────────────────────────────────────────────

def play_file(path: str, bt_sink: str = "") -> None:
    """BT speaker yoki default da ijro etish."""
    try:
        if bt_sink:
            subprocess.run(["pw-play", "--target", bt_sink, path],
                           capture_output=True, timeout=10)
        else:
            subprocess.run(["aplay", path], capture_output=True, timeout=10)
    except Exception:
        pass


# ─── Config yangilash ─────────────────────────────────────────────────────────

def update_config(input_device: str) -> None:
    if not CONFIG_PATH.exists():
        print(f"  ! config.yaml topilmadi: {CONFIG_PATH}")
        return
    with open(CONFIG_PATH) as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("audio", {})["input_device"] = input_device
    # output_device ni ham auto/bluetooth qo'yish
    cfg["audio"]["output_device"] = "bluetooth"
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(cfg, f, default_flow_style=False, allow_unicode=True)
    print(f"  ✓ config.yaml yangilandi: input_device={input_device}, output_device=bluetooth")


# ─── Asosiy test ─────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Audio qurilmalar testi")
    parser.add_argument("--set", choices=["usb", "bluetooth", "auto"],
                        help="Config ni to'g'ridan-to'g'ri o'rnatish (test qilmasdan)")
    parser.add_argument("--no-play", action="store_true",
                        help="Yozilgan faylni qayta ijro etmaslik")
    args = parser.parse_args()

    print()
    print("═" * 55)
    print("  Bender — Audio Qurilma Testi")
    print("═" * 55)

    # Qurilmalarni topish
    usb_mic  = find_usb_mic()
    bt_src   = find_bt_source()
    bt_sink  = find_bt_sink()

    print()
    print(f"  USB mikrofon:  {usb_mic  or '— topilmadi'}")
    print(f"  BT mikrofon:   {bt_src   or '— topilmadi (ulang!)'}")
    print(f"  BT speaker:    {bt_sink  or '— topilmadi'}")
    print()

    # --set rejimi: test qilmasdan yozish
    if args.set:
        update_config(args.set)
        print(f"  Sozlama saqlandi: input_device={args.set}")
        print()
        return

    if not usb_mic and not bt_src:
        print("  ✗ Hech qanday mikrofon topilmadi!")
        sys.exit(1)

    results = {}
    duration = 3.0

    # USB mic testi
    if usb_mic:
        print("─" * 55)
        print("  [1/2] USB mikrofon testi")
        print(f"  Qurilma: {usb_mic}")
        input("  ENTER bosing va 3 soniya gapiring → ")

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm") as f:
            usb_path = f.name

        ok = record_alsa(usb_mic, duration, usb_path)
        if ok:
            m = measure_wav(usb_path)
            s = score_mic(m)
            results["usb"] = {"path": usb_path, "metrics": m, "score": s}
            print(f"  RMS: {m['rms']:.0f}  |  Bg noise: {m['bg_rms']:.0f}  |  SNR: {m['snr_db']:.1f}dB  |  Ball: {s:.0f}/100")
            if m["clipping"]:
                print("  ⚠  Clipping! Ovoz juda baland.")
        else:
            print("  ✗ Yozib olish muvaffaqiyatsiz")

    # BT mic testi
    if bt_src:
        print()
        print("─" * 55)
        print("  [2/2] Bluetooth mikrofon testi")
        print(f"  Qurilma: {bt_src}")
        input("  ENTER bosing va 3 soniya gapiring → ")

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm") as f:
            bt_path = f.name

        ok = record_pipewire(bt_src, duration, bt_path)
        if ok:
            m = measure_wav(bt_path)
            s = score_mic(m)
            results["bluetooth"] = {"path": bt_path, "metrics": m, "score": s}
            print(f"  RMS: {m['rms']:.0f}  |  Bg noise: {m['bg_rms']:.0f}  |  SNR: {m['snr_db']:.1f}dB  |  Ball: {s:.0f}/100")
            if m["clipping"]:
                print("  ⚠  Clipping! Ovoz juda baland.")
        else:
            print("  ✗ Yozib olish muvaffaqiyatsiz")

    # Natijalar
    print()
    print("═" * 55)
    print("  NATIJA")
    print("═" * 55)
    print()

    if not results:
        print("  ✗ Hech qanday test muvaffaqiyatli bo'lmadi")
        sys.exit(1)

    # Yaratilgan fayllarni ijro etish
    if not args.no_play and bt_sink:
        for name, data in results.items():
            if Path(data["path"]).exists():
                print(f"  ▶ {name} yozuvini eshitish...")
                play_file(data["path"], bt_sink)

    # Tavsiya
    if len(results) == 2:
        usb_score = results["usb"]["score"]
        bt_score  = results["bluetooth"]["score"]
        print(f"  USB   ball: {usb_score:.0f}/100")
        print(f"  BT    ball: {bt_score:.0f}/100")
        print()
        if usb_score >= bt_score:
            winner = "usb"
            print("  → USB mikrofon yaxshiroq (tavsiya etiladi)")
        else:
            winner = "bluetooth"
            print("  → Bluetooth mikrofon yaxshiroq (tavsiya etiladi)")
    elif "usb" in results:
        winner = "usb"
        print("  → Faqat USB mikrofon mavjud")
    else:
        winner = "bluetooth"
        print("  → Faqat Bluetooth mikrofon mavjud")

    print()
    choice = input(f"  Tanlash ({winner} tavsiya) [usb/bluetooth/auto/Enter={winner}]: ").strip().lower()
    if choice == "":
        choice = winner
    if choice not in ("usb", "bluetooth", "auto"):
        choice = winner

    update_config(choice)
    print()
    print(f"  ✓ Sozlama saqlandi: {choice}")
    print()
    print("  Xizmatni qayta ishlating:")
    print("    systemctl --user restart alisa")
    print()

    # Temp fayllarni tozalash
    for data in results.values():
        Path(data["path"]).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
