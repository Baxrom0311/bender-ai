#!/usr/bin/env python3
"""
Local wake word model o'qitish — Colab shart emas.

Algoritm:
  Positive: 50 "bender" sample (yig'ilgan)
  Negative: fon shovqini (hozir yozib olinadi) + random noise
  Model: MFCC features → SVM classifier → .pkl fayl

Natija: wake_models/bender_local.pkl
"""

import sys, wave, time, subprocess, tempfile, pickle
from pathlib import Path

import numpy as np
from python_speech_features import mfcc
from sklearn.svm import SVC
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.model_selection import cross_val_score

ROOT        = Path(__file__).parent.parent  # project root
SAMPLES_DIR = ROOT / "wake_models" / "bender_samples"
MODEL_OUT   = ROOT / "wake_models" / "bender_local.pkl"
NOISE_TMP   = "/dev/shm/bg_noise.wav"

SR          = 16000
CHUNK_SEC   = 0.8          # har bir chunk uzunligi (so'z uzunligiga mos)
N_MFCC      = 16           # MFCC koeffitsientlar soni
CHUNK_SAMP  = int(SR * CHUNK_SEC)


# ─────────────────────────────────────────
def load_wav(path) -> np.ndarray:
    with wave.open(str(path)) as w:
        frames = w.readframes(w.getnframes())
    audio = np.frombuffer(frames, np.int16).astype(np.float32) / 32768.0
    return audio


def extract_features(audio: np.ndarray) -> np.ndarray:
    """MFCC + delta + delta-delta → 1D vektor."""
    # Uzunlikni standartlashtirish
    if len(audio) < CHUNK_SAMP:
        audio = np.pad(audio, (0, CHUNK_SAMP - len(audio)))
    else:
        audio = audio[:CHUNK_SAMP]

    # MFCC
    m = mfcc(audio, samplerate=SR, numcep=N_MFCC, nfilt=26,
             winlen=0.025, winstep=0.01, appendEnergy=True)

    # Delta (birinchi tartib)
    def delta(feat, N=2):
        n = len(feat)
        d = np.zeros_like(feat)
        for t in range(n):
            num = sum(k * (feat[min(t+k,n-1)] - feat[max(t-k,0)])
                      for k in range(1, N+1))
            denom = 2 * sum(k*k for k in range(1, N+1))
            d[t] = num / denom
        return d

    d1 = delta(m)
    d2 = delta(d1)

    feat = np.concatenate([m, d1, d2], axis=1)  # (T, N_MFCC*3)

    # Mean + std → kompakt vektor
    return np.concatenate([feat.mean(axis=0), feat.std(axis=0)])


# ─────────────────────────────────────────
def record_background(duration=20):
    """Fon shovqinini yozib olish."""
    try:
        from alisa.voice.audio_io import ALSA_INPUT
    except Exception:
        ALSA_INPUT = "default"

    print(f"\n{'='*50}")
    print("FON SHOVQINI YOZISH")
    print(f"{'='*50}")
    print(f"  {duration} soniya JIMLIK SAQLANG (gapirmang)")
    print("  Bu 'Bender' emas degan narsalarni o'rgatadi")
    print()
    for i in range(3, 0, -1):
        print(f"  {i}...", end=" ", flush=True)
        time.sleep(1)
    print("YOZILMOQDA...")

    subprocess.run(
        ["arecord", "-D", ALSA_INPUT, "-f", "S16_LE",
         "-r", str(SR), "-c", "1", "-d", str(duration), NOISE_TMP],
        capture_output=True, timeout=duration + 5
    )
    print("  Fon shovqini yozildi.\n")


def slice_noise(noise_audio: np.ndarray, n_chunks: int) -> list:
    """Fon audiosini CHUNK_SAMP uzunlikdagi bo'laklarga kesish."""
    chunks = []
    step = max(CHUNK_SAMP // 2, 1)
    for i in range(0, len(noise_audio) - CHUNK_SAMP, step):
        chunk = noise_audio[i:i+CHUNK_SAMP]
        rms = np.sqrt(np.mean(chunk**2))
        if rms < 0.15:   # juda baland shovqin emas
            chunks.append(chunk)
        if len(chunks) >= n_chunks:
            break
    return chunks


def augment(audio: np.ndarray) -> list:
    """Bir sampledan ko'proq variant yaratish (data augmentation)."""
    variants = [audio]
    # Tezlik o'zgartirish (pitch shift simulatsiyasi)
    for speed in [0.9, 1.1]:
        n = int(len(audio) * speed)
        indices = np.linspace(0, len(audio)-1, n).astype(int)
        variants.append(audio[indices])
    # Shovqin qo'shish
    noise = np.random.randn(len(audio)).astype(np.float32) * 0.005
    variants.append(audio + noise)
    return variants


# ─────────────────────────────────────────
def main():
    print("\n" + "="*50)
    print("  Bender Wake Word — Local O'qitish")
    print("="*50)

    # 1. Positive samplelar
    pos_files = sorted(SAMPLES_DIR.glob("*.wav"))
    if len(pos_files) < 20:
        print(f"❌ Kamida 20 sample kerak. Hozir: {len(pos_files)}")
        print("   ./collect_bender.sh ni ishga tushiring")
        sys.exit(1)

    print(f"\n[1/4] Positive samplelar yuklanmoqda: {len(pos_files)} ta...")
    X_pos = []
    for f in pos_files:
        audio = load_wav(f)
        for variant in augment(audio):
            try:
                feat = extract_features(variant)
                X_pos.append(feat)
            except Exception:
                pass
    print(f"      Augmentatsiyadan keyin: {len(X_pos)} ta vektor")

    # 2. Negative samplelar (fon shovqini)
    print(f"\n[2/4] Fon shovqini yozish...")
    record_background(duration=20)

    neg_samples = []
    if Path(NOISE_TMP).exists():
        noise_audio = load_wav(NOISE_TMP)
        neg_chunks = slice_noise(noise_audio, len(X_pos) * 2)
        for chunk in neg_chunks:
            try:
                feat = extract_features(chunk)
                neg_samples.append(feat)
            except Exception:
                pass
        print(f"      Fon chunk lari: {len(neg_samples)} ta")

    # Random noise — turli darajalar
    for level in [0.005, 0.01, 0.02, 0.05]:
        for _ in range(40):
            noise = np.random.randn(CHUNK_SAMP).astype(np.float32) * level
            try:
                neg_samples.append(extract_features(noise))
            except Exception:
                pass

    # Fon + random aralash
    if Path(NOISE_TMP).exists():
        noise_audio = load_wav(NOISE_TMP)
        for i in range(len(neg_samples), len(neg_samples) + 100):
            start = (i * CHUNK_SAMP // 2) % max(1, len(noise_audio) - CHUNK_SAMP)
            chunk = noise_audio[start:start + CHUNK_SAMP]
            noise_add = np.random.randn(len(chunk)).astype(np.float32) * 0.01
            try:
                neg_samples.append(extract_features((chunk + noise_add).astype(np.int16)))
            except Exception:
                pass

    print(f"      Jami negative: {len(neg_samples)} ta")

    # 3. Ma'lumotlar to'plami
    print(f"\n[3/4] Model o'qitilmoqda...")
    X = np.array(X_pos + neg_samples)
    y = np.array([1]*len(X_pos) + [0]*len(neg_samples))

    print(f"      Dataset: {len(X_pos)} positive + {len(neg_samples)} negative")

    # SVM Pipeline
    model = Pipeline([
        ("scaler", StandardScaler()),
        ("svm", SVC(kernel="rbf", C=5.0, gamma="scale",
                    probability=True, class_weight="balanced")),
    ])

    # Cross-validation
    scores = cross_val_score(model, X, y, cv=5, scoring="f1")
    print(f"      Cross-val F1: {scores.mean():.3f} ± {scores.std():.3f}")

    # To'liq o'qitish
    model.fit(X, y)

    # 4. Saqlash
    print(f"\n[4/4] Model saqlanmoqda...")
    MODEL_OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(MODEL_OUT, "wb") as f:
        pickle.dump({
            "model": model,
            "sr": SR,
            "chunk_sec": CHUNK_SEC,
            "n_mfcc": N_MFCC,
            "version": "1.0",
        }, f)

    size_kb = MODEL_OUT.stat().st_size // 1024
    print(f"      Saqlandi: {MODEL_OUT} ({size_kb}KB)")

    # Test
    print(f"\n{'='*50}")
    print("  Natija:")
    print(f"  F1 Score:  {scores.mean():.1%}")
    print(f"  Model:     {MODEL_OUT.name}")
    if scores.mean() >= 0.80:
        print("  Holat:     ✅ Yaxshi — ishga tushirishga tayyor")
    elif scores.mean() >= 0.65:
        print("  Holat:     ⚠️  O'rtacha — ko'proq sample yig'ing")
    else:
        print("  Holat:     ❌ Yomon — 100+ sample yig'ing")

    print(f"\n  Keyingi qadam:")
    print(f"  systemctl --user restart alisa")
    print(f"{'='*50}\n")


if __name__ == "__main__":
    main()
