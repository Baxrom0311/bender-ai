#!/usr/bin/env python3
"""USB va Bluetooth mikrofon sifatini solishtirish — avtomatik countdown."""
import sys, os, time, wave, subprocess, numpy as np
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))

import logging; logging.disable(logging.CRITICAL)
os.environ.setdefault('PYTHONWARNINGS', 'ignore')

PROJECT = __import__('pathlib').Path(__file__).parent.parent
TEST_PHRASE = "Bugun havo juda yaxshi, Toshkentda quyosh chiqdi"
DURATION = 5  # soniya


def countdown(msg="GAPIRING", secs=3):
    """Kichik countdown."""
    print(f"\n  {msg} uchun tayorlanin:")
    for i in range(secs, 0, -1):
        print(f"    {i}...", flush=True)
        time.sleep(1)
    print("  🎤  GAPIRING!\n")


def measure(data: np.ndarray) -> dict:
    rms  = float(np.sqrt(np.mean(data ** 2)))
    peak = float(np.max(np.abs(data)))
    bg   = float(np.sqrt(np.mean(data[-8000:] ** 2)))
    snr  = 20 * np.log10(rms / (bg + 1))
    return {"rms": rms, "peak": peak, "bg": bg, "snr": snr}


def print_metrics(m):
    rms_ok = m['rms'] > 400
    bg_ok  = m['bg']  < 500
    snr_ok = m['snr'] > 5
    print(f"  Signal RMS : {m['rms']:>6.0f}   {'✓' if rms_ok else '⚠ past'}")
    print(f"  Fon shovq  : {m['bg']:>6.0f}   {'✓ toza' if bg_ok else '⚠ shovqinli'}")
    print(f"  SNR        : {m['snr']:>6.1f} dB  {'✓' if snr_ok else '⚠'}")


def run_stt(wav_path: str) -> tuple:
    from alisa.voice.stt import transcribe
    with open(wav_path, 'rb') as f:
        audio_bytes = f.read()
    result = transcribe(audio_bytes) or ""
    t_words = TEST_PHRASE.lower().split()
    ok  = sum(1 for w in t_words if w in result.lower())
    acc = ok / len(t_words) * 100
    return result, acc


def test_usb() -> dict | None:
    device = "plughw:0,0"
    print()
    print("─" * 52)
    print("  1/2 — USB MIKROFON")
    print(f"  Qurilma: {device}")
    print("─" * 52)
    print(f'\n  Gap: "{TEST_PHRASE}"\n')

    countdown("USB mikrofon", secs=3)

    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm")
    p = tmp.name; tmp.close()

    r = subprocess.run(
        ["arecord", "-D", device, "-f", "S16_LE", "-r", "16000",
         "-c", "1", "-d", str(DURATION), p],
        capture_output=True
    )

    if r.returncode != 0 or not os.path.exists(p):
        print(f"  ✗ arecord xato: {r.stderr.decode(errors='ignore')[:80]}")
        return None

    with wave.open(p) as wf:
        data = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32)

    m = measure(data)
    print_metrics(m)

    print("\n  STT...", flush=True)
    text, acc = run_stt(p)
    os.unlink(p)

    print(f'  Kutilgan  : "{TEST_PHRASE}"')
    print(f'  Eshitildi : "{text}"')
    print(f"  Aniqlik   : {acc:.0f}%")
    return {**m, "accuracy": acc, "text": text}


def test_bt() -> dict | None:
    from alisa.voice.audio_io import _find_bt_source
    bt_src = _find_bt_source()

    if not bt_src:
        print("\n  ─" * 26)
        print("  2/2 — BLUETOOTH MIKROFON")
        print("  ✗ BT mikrofon topilmadi (kalonka ulangan?)")
        return None

    print()
    print("─" * 52)
    print("  2/2 — BLUETOOTH MIKROFON")
    print(f"  Qurilma: {bt_src}")
    print("─" * 52)
    print(f'\n  Gap: "{TEST_PHRASE}"\n')

    countdown("BT mikrofon", secs=3)

    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir="/dev/shm")
    p = tmp.name; tmp.close()

    proc = subprocess.Popen(
        ["pw-record", "--format", "s16", "--rate", "16000",
         "--channels", "1", "--target", bt_src, p],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    time.sleep(DURATION + 0.5)
    proc.terminate()
    try: proc.wait(timeout=3)
    except: proc.kill()

    if not os.path.exists(p) or os.path.getsize(p) < 200:
        print("  ✗ BT yozib olish muvaffaqiyatsiz")
        return None

    # pw-record ba'zan raw PCM chiqaradi — ffmpeg bilan WAV ga o'giramiz
    p_wav = p.replace(".wav", "_out.wav")
    conv = subprocess.run(
        ["ffmpeg", "-y", "-f", "s16le", "-ar", "16000", "-ac", "1",
         "-i", p, p_wav],
        capture_output=True
    )
    if conv.returncode == 0 and os.path.exists(p_wav):
        os.unlink(p); p = p_wav
    # Agar allaqachon WAV bo'lsa ham ffmpeg avtomatik tanlaydi
    else:
        conv2 = subprocess.run(
            ["ffmpeg", "-y", "-i", p, "-ar", "16000", "-ac", "1", p_wav],
            capture_output=True
        )
        if conv2.returncode == 0: os.unlink(p); p = p_wav

    try:
        with wave.open(p) as wf:
            data = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32)
    except Exception:
        data = np.frombuffer(open(p, 'rb').read(), np.int16).astype(np.float32)

    m = measure(data)
    print_metrics(m)

    print("\n  STT...", flush=True)
    text, acc = run_stt(p)
    os.unlink(p)

    print(f'  Kutilgan  : "{TEST_PHRASE}"')
    print(f'  Eshitildi : "{text}"')
    print(f"  Aniqlik   : {acc:.0f}%")
    return {**m, "accuracy": acc, "text": text}


def save_config(winner: str):
    import yaml
    cfg_path = PROJECT / "config.yaml"
    with open(cfg_path) as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("audio", {})["input_device"] = winner
    with open(cfg_path, "w") as f:
        yaml.dump(cfg, f, default_flow_style=False, allow_unicode=True)
    print(f"  ✓ config.yaml: input_device = {winner}")


def main():
    print()
    print("═" * 52)
    print("  BENDER — Mikrofon Sifat Testi")
    print(f'  Gap: "{TEST_PHRASE}"')
    print("═" * 52)

    usb = test_usb()

    print()
    time.sleep(1)

    bt = test_bt()

    # ── NATIJA ──
    print()
    print("═" * 52)
    print("  YAKUNIY NATIJA")
    print("═" * 52)
    print()

    if usb and bt:
        # ball = 30% SNR + 70% STT aniqlik
        usb_score = usb["snr"] * 0.3 + usb["accuracy"] * 0.7
        bt_score  = bt["snr"]  * 0.3 + bt["accuracy"]  * 0.7

        print(f"  USB  — RMS:{usb['rms']:>5.0f}  SNR:{usb['snr']:>5.1f}dB"
              f"  Aniqlik:{usb['accuracy']:>3.0f}%  Ball:{usb_score:.1f}")
        print(f"  BT   — RMS:{bt['rms']:>5.0f}  SNR:{bt['snr']:>5.1f}dB"
              f"  Aniqlik:{bt['accuracy']:>3.0f}%  Ball:{bt_score:.1f}")
        print()
        winner = "usb" if usb_score >= bt_score else "bluetooth"
        print(f"  → Tavsiya: {winner.upper()} mikrofon")

    elif usb:
        winner = "usb"
        print("  → USB mikrofon (BT test qilinmadi)")
    elif bt:
        winner = "bluetooth"
        print("  → Bluetooth mikrofon (USB test qilinmadi)")
    else:
        print("  ✗ Hech biri ishlamadi — mic ulangan?")
        sys.exit(1)

    print()
    save_config(winner)
    print()
    print("  Qayta ishga tushirish:")
    print("    systemctl --user restart alisa")
    print()


if __name__ == "__main__":
    main()
