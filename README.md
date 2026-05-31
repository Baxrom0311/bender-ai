# Bender AI — Local O'zbek Ovozli Yordamchi

Raspberry Pi 5 da ishlaydigan mahalliy o'zbek tilidagi ovozli yordamchi.
Bluetooth speaker, USB/BT mikrofon, va ko'plab LLM provayderlarni qo'llab-quvvatlaydi.

## Xususiyatlar

- **Wake word** — "Bender" deb chaqirish (Porcupine / openWakeWord / Energy+STT)
- **STT** — faster-whisper (`BlueRaccoon/whisper-small-uz` — fine-tuned o'zbek modeli)
- **LLM** — Fallback zanjiri: Gemini → DeepSeek → Grok → Claude → Ollama (local)
- **TTS** — edge-tts (Sardor/Madina ovozi, online) → espeak-ng (offline zahira)
- **Audio** — Bluetooth speaker (PipeWire) + USB mic yoki BT mic
- **Telegram bot** — `/ask`, `/status`, `/memory` buyruqlari
- **Home Assistant** — O'zbek ovoz buyruqlari orqali smart home boshqaruvi
- **Web panel** — `http://localhost:8080` (sozlamalar, monitoring)

## Tez Boshlash

```bash
# 1. Clone
git clone <repo-url> && cd bender-ai

# 2. Virtual environment
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. Config
cp config.yaml.example config.yaml
# config.yaml ni oching va API kalitlarini kiriting

# 4. Audio qurilma tanlash (BT vs USB test)
python scripts/audio_test.py

# 5. Ishga tushirish
bash start.sh
```

## Ishga Tushirish

```bash
# Barcha rejimlar (voice + telegram + reception + web)
python main.py --mode all

# Faqat ovoz rejimi
python main.py --mode voice

# Faqat Telegram
python main.py --mode telegram

# Background sifatida (systemd)
systemctl --user start alisa
systemctl --user status alisa
journalctl --user -u alisa -f
```

## Audio Sozlash

Bluetooth speaker va USB/BT mikrofon o'rtasida tanlash:

```bash
# Interaktiv test va tanlash
python scripts/audio_test.py

# Qo'lda o'rnatish
python scripts/audio_test.py --set usb        # USB mic
python scripts/audio_test.py --set bluetooth   # BT mic
python scripts/audio_test.py --set auto        # Avtomatik
```

`config.yaml` da ham o'zgartirish mumkin:
```yaml
audio:
  input_device: auto    # auto | usb | bluetooth
  output_device: auto   # auto | bluetooth
```

## Testlar

```bash
# Barcha testlar
.venv/bin/python -m pytest tests/

# Bitta fayl
.venv/bin/python -m pytest tests/test_assistant.py -v

# Filtrlash
.venv/bin/python -m pytest tests/ -k "test_llm" -v
```

## Modul Testi (birma-bir)

```bash
# 1. Audio qurilmalar
python -c "from alisa.voice.audio_io import test_audio_devices; import json; print(json.dumps(test_audio_devices(), indent=2))"

# 2. STT testi (5s yozib, matnga aylantirish)
python -c "
from alisa.voice.audio_io import record_audio
from alisa.voice.stt import transcribe
data = record_audio(5); text = transcribe(data); print('STT:', text)
"

# 3. TTS testi
python -c "
from alisa.voice.tts import synthesize
from alisa.voice.audio_io import play_audio
p = synthesize('Assalomu alaykum!'); play_audio(p) if p else print('TTS failed')
"

# 4. LLM testi
python -c "
import asyncio
from alisa.brain.llm_manager import get_llm_manager
async def t(): return await get_llm_manager().generate('Salom, qanday ish qila olasan?')
print(asyncio.run(t()))
"

# 5. Wake word testi
python -c "
import asyncio
from alisa.voice.wake_word import detect_wake_word
asyncio.run(detect_wake_word(lambda: print('WAKE!')))
"
```

## Fayl Strukturasi

```
bender-ai/
├── main.py              — Asosiy kirish nuqtasi
├── start.sh             — Ishga tushirish skripti
├── config.yaml.example  — Config namunasi
├── requirements.txt
│
├── alisa/               — Asosiy paket
│   ├── core/            — Config, assistant loop, til aniqlash
│   ├── voice/           — STT, TTS, wake word, audio I/O
│   ├── brain/           — LLM manager, provayderlar, xotira
│   ├── services/        — HA, scheduler, web panel, health
│   ├── telegram/        — Telegram bot
│   └── reception/       — Resepsiya rejimi
│
├── scripts/             — Yordamchi skriptlar
│   ├── audio_test.py    — BT vs USB mic test va tanlash
│   ├── recalibrate.sh   — Shovqin profilini yangilash
│   ├── collect_bender.sh — Wake word sample yig'ish
│   └── train_local.py   — Local model o'qitish
│
├── setup/               — O'rnatish
│   ├── install.sh
│   └── systemd/
│
├── docs/                — Hujjatlar
│   ├── home_assistant.md
│   ├── telegram.md
│   └── deployment.md
│
└── tests/               — Testlar
```

## Config Asosiy Sozlamalar

| Kalit | Tavsif |
|-------|--------|
| `stt.model` | STT modeli (`BlueRaccoon/whisper-small-uz`) |
| `tts.engine` | `espeak` (offline) / `online` / `auto` |
| `tts.voice` | Edge-TTS ovozi (`uz-UZ-SardorNeural`) |
| `audio.input_device` | `auto` / `usb` / `bluetooth` |
| `audio.output_device` | `auto` / `bluetooth` |
| `wake_word.keyword` | Wake word (`bender`) |
| `llm.providers` | LLM provayderlar (API kalitlari bilan) |
| `telegram.bot_token` | Telegram bot tokeni |

## Muhim Eslatmalar

- **Audio**: sounddevice/portaudio Pi hardwareda ishlamaydi — faqat `arecord`/`aplay` (ALSA) va `pw-play`/`pw-record` (PipeWire/BT) ishlatiladi
- **Bluetooth**: PipeWire orqali (`wpctl`, `pw-play`, `pw-record`) — `pactl` ham ishlaydi
- **Noise profil**: `noise.prof` hardware-specific, git da saqlanmaydi — `scripts/recalibrate.sh` bilan qayta yaratiladi
- **Wake word model**: `wake_models/*.pkl` / `*.onnx` git da saqlanmaydi — qurilmada o'qitiladi

## Litsenziya

MIT
