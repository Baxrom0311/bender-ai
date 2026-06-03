"""
OLED display manager — JM D096D1 (128×64, SSD1306, I2C 0x3C)

Ko'rinish:
  ┌──────────────────────────────┐
  │ Bender AI          ▁▃▅█     │  ← WiFi Nokia bars (yoki ✕)
  │──────────────────────────────│
  │ Salom, bugun havo            │  ← Oxirgi STT matni
  │ qanday?                      │
  └──────────────────────────────┘

Ishlatish:
  from v2.display import OLEDDisplay
  disp = OLEDDisplay()
  disp.start()
  disp.set_stt("Salom!")
  disp.set_state("listening")   # idle | listening | thinking | playing
"""

import subprocess
import re
import threading
import time
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
    from luma.core.interface.serial import i2c as i2c_serial
    from luma.oled.device import ssd1306
    _DEPS_OK = True
except ImportError:
    _DEPS_OK = False

W, H = 128, 64
I2C_PORT    = 1
I2C_ADDRESS = 0x3C

_FONT_PATH = "/usr/share/fonts/truetype/freefont/FreeSans.ttf"
_FONT_MONO = "/usr/share/fonts/truetype/freefont/FreeMono.ttf"


def _load_font(size: int, mono: bool = False) -> "ImageFont":
    path = _FONT_MONO if mono else _FONT_PATH
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        return ImageFont.load_default()


def _wifi_bars() -> int:
    """WiFi signal kuchi → 0-4 bars, -1 = ulanmagan."""
    try:
        r = subprocess.run(["iwconfig", "wlan0"], capture_output=True, text=True, timeout=2)
        out = r.stdout
        if "ESSID:off" in out or "Not-Associated" in out or "Access Point: Not-Associated" in out:
            return -1
        m = re.search(r"Signal level=(-\d+)\s*dBm", out)
        if not m:
            # Boshqa format: "Signal level=X/Y"
            m2 = re.search(r"Signal level=(\d+)/(\d+)", out)
            if m2:
                ratio = int(m2.group(1)) / int(m2.group(2))
                return max(1, round(ratio * 4))
            return 2   # ulanganbu aniqlanmasa 2 deb hisobla
        rssi = int(m.group(1))
        if rssi >= -50: return 4
        if rssi >= -62: return 3
        if rssi >= -72: return 2
        if rssi >= -80: return 1
        return 0
    except FileNotFoundError:
        try:
            r = subprocess.run(["iw", "dev", "wlan0", "link"],
                               capture_output=True, text=True, timeout=2)
            if "Not connected" in r.stdout:
                return -1
            m = re.search(r"signal:\s*(-\d+)\s*dBm", r.stdout)
            if m:
                rssi = int(m.group(1))
                if rssi >= -50: return 4
                if rssi >= -62: return 3
                if rssi >= -72: return 2
                return 1
            return 2
        except Exception:
            return -1
    except Exception:
        return -1


def _wrap(text: str, max_chars: int = 21) -> list[str]:
    """Matnni max_chars belgi kengligi bilan qatorlarga bo'lish."""
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) <= max_chars:
            cur = (cur + " " + w).strip()
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


# Holat uchun ikonkalar (ASCII)
_STATE_ICON = {
    "idle":      "  ",
    "listening": "●",
    "thinking":  "⟳",
    "playing":   "♪",
    "error":     "!",
}


class OLEDDisplay:
    """128×64 SSD1306 OLED — fon threadida yangilanib turadi."""

    def __init__(self, i2c_port: int = I2C_PORT, address: int = I2C_ADDRESS):
        self._ok      = False
        self._lock    = threading.Lock()
        self._running = False
        self._stt     = ""
        self._state   = "idle"
        self._font9   = None
        self._font11  = None
        self._device  = None

        if not _DEPS_OK:
            print("[display] luma.oled yoki Pillow o'rnatilmagan — ekran o'chirildi")
            return

        try:
            serial      = i2c_serial(port=i2c_port, address=address)
            self._device = ssd1306(serial, width=W, height=H)
            self._font9  = _load_font(9)
            self._font11 = _load_font(11)
            self._ok     = True
        except Exception as e:
            print(f"[display] OLED ulanmadi: {e}")

    # ── Public API ────────────────────────────────────────────────────────────

    def set_stt(self, text: str):
        with self._lock:
            self._stt = text.strip()[:200]

    def set_state(self, state: str):
        """idle | listening | thinking | playing | error"""
        with self._lock:
            self._state = state

    def start(self, refresh_sec: float = 2.0):
        if not self._ok:
            return
        self._running = True
        t = threading.Thread(target=self._loop, args=(refresh_sec,), daemon=True)
        t.start()

    def stop(self):
        self._running = False
        if self._device:
            try:
                self._device.cleanup()
            except Exception:
                pass

    # ── Rendering ─────────────────────────────────────────────────────────────

    def _draw(self):
        img  = Image.new("1", (W, H), 0)
        draw = ImageDraw.Draw(img)

        bars  = _wifi_bars()
        state = self._state
        stt   = self._stt

        # ── Yuqori qator: sarlavha + holat + WiFi ────────────────────────────
        title = f"Bender  {_STATE_ICON.get(state, '')}"
        draw.text((0, 0), title, font=self._font11, fill=1)

        # Nokia WiFi bars (o'ng tomonda, yuqorida)
        bx = W - 22
        by = 1
        if bars < 0:
            # X — ulanmagan
            draw.line([(bx,    by),    (bx+10, by+10)], fill=1, width=1)
            draw.line([(bx+10, by),    (bx,    by+10)], fill=1, width=1)
        else:
            # 4 ta tayoqcha
            heights = [3, 5, 8, 11]
            for i in range(4):
                x  = bx + i * 5
                h  = heights[i]
                y0 = by + 11 - h
                y1 = by + 11
                if i < bars:
                    draw.rectangle([x, y0, x + 3, y1], fill=1)
                else:
                    draw.rectangle([x, y0, x + 3, y1], outline=1)

        # Ajratuvchi chiziq
        draw.line([(0, 14), (W, 14)], fill=1)

        # ── Quyi qism: STT matni ─────────────────────────────────────────────
        if not stt:
            placeholder = {
                "idle":      "Tayyor...",
                "listening": "Tinglayapman...",
                "thinking":  "O'ylayapman...",
                "playing":   "♪ Musiqa...",
                "error":     "Xato!",
            }.get(state, "...")
            draw.text((0, 18), placeholder, font=self._font9, fill=1)
        else:
            lines = _wrap(stt, 21)[:3]   # max 3 qator
            for idx, line in enumerate(lines):
                draw.text((0, 18 + idx * 15), line, font=self._font9, fill=1)

        self._device.display(img)

    def _loop(self, refresh_sec: float):
        while self._running:
            try:
                with self._lock:
                    self._draw()
            except Exception as e:
                pass   # ekran xatosi dasturni to'xtatmasin
            time.sleep(refresh_sec)
