"""
Bender Smart Home — MQTT client (Raspberry Pi tomoni)

ESP32 bilan WiFi/MQTT orqali muloqot qiladi:
  - LED: yoq/o'chir/toggle
  - Servo: eshikni och/yop
  - DHT22: harorat va namlikni o'qi

MQTT broker: Mosquitto (Pi da ishlaydi)
  sudo apt install mosquitto mosquitto-clients
  sudo systemctl enable --now mosquitto
"""

import json
import os
import threading
import time
from typing import Callable

try:
    import paho.mqtt.client as mqtt_client
    _MQTT_OK = True
except ImportError:
    _MQTT_OK = False

MQTT_BROKER = "localhost"
MQTT_PORT   = 1883
MQTT_TOPIC_PREFIX = "bender"

# Qurilma nomlari (ESP32 konfiguratsiyasi bilan bir xil bo'lishi shart)
# pastki=LED:33+servo:13 | pianina=LED:26 | shkaf=LED:27 | DHT22:14
ROOMS = ["pastki", "pianina", "shkaf"]


class SmartHome:
    """ESP32 bilan MQTT orqali muloqot."""

    def __init__(self, broker: str = MQTT_BROKER, port: int = MQTT_PORT):
        self._ok      = False
        self._client  = None
        self._lock    = threading.Lock()
        self._state   = {
            "led":   {r: "off" for r in ROOMS},
            "servo": {r: "closed" for r in ROOMS},
            "dht22": {"temp": None, "hum": None},
            "online": False,
        }
        self._callbacks: list[Callable] = []

        if not _MQTT_OK:
            print("[smart_home] paho-mqtt o'rnatilmagan")
            return

        self._client = mqtt_client.Client(client_id=f"bender-pi-{os.getpid()}")
        self._client.on_connect    = self._on_connect
        self._client.on_message    = self._on_message
        self._client.on_disconnect = self._on_disconnect

        try:
            self._client.connect(broker, port, keepalive=60)
            self._client.loop_start()
            time.sleep(0.5)
            self._ok = True
            print(f"[smart_home] MQTT broker: {broker}:{port}")
        except Exception as e:
            print(f"[smart_home] MQTT ulanmadi: {e}")

    # ── MQTT callbacks ────────────────────────────────────────────────────────

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            print("[smart_home] MQTT ulandi")
            # Barcha status topiclariga obuna
            client.subscribe(f"{MQTT_TOPIC_PREFIX}/status/#")
        else:
            print(f"[smart_home] MQTT xato: rc={rc}")

    def _on_disconnect(self, client, userdata, rc):
        print(f"[smart_home] MQTT uzildi (rc={rc}), qayta ulanmoqda...")
        with self._lock:
            self._state["online"] = False

    def _on_message(self, client, userdata, msg):
        topic   = msg.topic
        payload = msg.payload.decode("utf-8", errors="ignore").strip()

        with self._lock:
            # bender/status/online
            if topic == f"{MQTT_TOPIC_PREFIX}/status/online":
                self._state["online"] = (payload == "1")

            # bender/status/led/{xona}
            elif topic.startswith(f"{MQTT_TOPIC_PREFIX}/status/led/"):
                room = topic.split("/")[-1]
                if room in self._state["led"]:
                    self._state["led"][room] = payload

            # bender/status/servo/{xona}
            elif topic.startswith(f"{MQTT_TOPIC_PREFIX}/status/servo/"):
                room = topic.split("/")[-1]
                if room in self._state["servo"]:
                    self._state["servo"][room] = payload

            # bender/status/dht22
            elif topic == f"{MQTT_TOPIC_PREFIX}/status/dht22":
                try:
                    data = json.loads(payload)
                    self._state["dht22"]["temp"] = data.get("temp")
                    self._state["dht22"]["hum"]  = data.get("hum")
                except Exception:
                    pass

        # Callback larni chaqirish
        for cb in self._callbacks:
            try:
                cb(topic, payload)
            except Exception:
                pass

    # ── Buyruqlar ─────────────────────────────────────────────────────────────

    def led(self, room: str, action: str) -> bool:
        """LED boshqarish. action: 'on' | 'off' | 'toggle'. room: 'all' ham qabul."""
        if not self._ok:
            return False
        topic = f"{MQTT_TOPIC_PREFIX}/cmd/led/{room}"
        self._client.publish(topic, action)
        return True

    def servo(self, room: str, action: str) -> bool:
        """Eshik boshqarish. action: 'open' | 'close'."""
        if not self._ok:
            return False
        topic = f"{MQTT_TOPIC_PREFIX}/cmd/servo/{room}"
        self._client.publish(topic, action)
        return True

    def request_sensors(self) -> dict | None:
        """DHT22 ma'lumotlarini so'rash va kutish."""
        if not self._ok:
            return None
        self._client.publish(f"{MQTT_TOPIC_PREFIX}/cmd/sensor/request", "1")
        time.sleep(1.5)   # ESP32 javob berishini kutish
        with self._lock:
            return dict(self._state["dht22"])

    # ── Holat o'qish ──────────────────────────────────────────────────────────

    def get_state(self) -> dict:
        with self._lock:
            return {
                "online": self._state["online"],
                "led":    dict(self._state["led"]),
                "servo":  dict(self._state["servo"]),
                "dht22":  dict(self._state["dht22"]),
            }

    def is_online(self) -> bool:
        with self._lock:
            return self._state["online"]

    def add_callback(self, fn: Callable):
        """Har MQTT message kelganda chaqiriladi."""
        self._callbacks.append(fn)

    def stop(self):
        if self._client:
            self._client.loop_stop()
            self._client.disconnect()


# Global instance
_smart_home: SmartHome | None = None


def get_smart_home() -> SmartHome:
    global _smart_home
    if _smart_home is None:
        _smart_home = SmartHome()
    return _smart_home


# ── Ovoz buyrug'ini parse qilish ──────────────────────────────────────────────

import re as _re

# ── Regex patterns (so'z ildizlari asosida) ───────────────────────────────────
# Har bir pattern manosiga mos iboralarning ildizlarini qamrab oladi

# Xona / qurilma
_RE_ROOM = {
    "pastki":  _re.compile(
        r"past(ki|da(gi)?|dan)?|нижн\w*|низ\w*|двер\w*|eshik\w*|floor|bottom|lower|door",
        _re.I),
    "pianina": _re.compile(
        r"pianina\w*|royal\w*|пианин\w*|piano\w*",
        _re.I),
    "shkaf":   _re.compile(
        r"shkaf\w*|шкаф\w*|cabinet\w*|shelf\w*|shelv\w*|wardrobe\w*|bookshelf\w*",
        _re.I),
    "all":     _re.compile(
        r"hamma\w*|barcha\w*|все\w*|везде|всё|every\w*|\ball\b",
        _re.I),
}

# Harakatlar — so'z ildizlari + qo'shimchalar bilan
_RE_LED_ON  = _re.compile(
    r"yoq(?!i|l)|yondir\w*|yorit\w*|yoqib|yoqil|yonsin"     # uz
    r"|включ\w*|зажг\w*|зажечь"                              # ru
    r"|\bon\b",                                               # en
    _re.I)

_RE_LED_OFF = _re.compile(
    r"o.chir\w*|söndür\w*|o.chirib|o.chiril"                 # uz (o'chir)
    r"|выключ\w*|погас\w*|потуш\w*"                          # ru
    r"|\boff\b|disable\w*",                                   # en
    _re.I)

_RE_DOOR_OPEN = _re.compile(
    r"\boch(?!ib\s*qo)|ochib\b|ochin\b|ochiq\b"              # uz
    r"|открой|открыв\w*|открыть"                             # ru
    r"|\bopen\b",                                             # en
    _re.I)

_RE_DOOR_CLOSE = _re.compile(
    r"\byop\w*"                                               # uz
    r"|закрой|закрыв\w*|закрыть"                             # ru
    r"|\bclose\b|\bshut\b",                                   # en
    _re.I)

_RE_SENSOR = _re.compile(
    r"harorat\w*|namlik\w*|temperatura\w*|issiqlik\w*"        # uz
    r"|havo\s*(qanday|necha|qancha|daraja|issiq|sovuq)?"      # uz: "havo qanday"
    r"|температур\w*|влажност\w*|климат\w*"                  # ru
    r"|temperature\w*|humidity\w*|\btemp\b|heat\w*",          # en
    _re.I)

# Smart home buyruqmi degan savol uchun — kamida bitta qurilma yoki harakat so'zi bo'lishi kerak
_RE_DEVICE_KW = _re.compile(
    r"chiroq\w*|chirog\w*|choq\w*|chirok\w*|chok\w*"                 # chiroq (STT xatolari: choq/chok)
    r"|lampa\w*|lamba\w*|led\b|svet\w*|свет\w*|лампоч\w*|lamp\w*|light\w*"
    r"|eshik\w*|дверь|двер\w*|door\w*"
    r"|shkaf\w*|шкаф\w*|cabinet\w*"
    r"|pianina\w*|пианин\w*|piano\w*"
    r"|past\w*|нижн\w*|bottom|floor",
    _re.I)


def parse_smart_home_cmd(text: str) -> dict | None:
    """
    Ovoz matnidan smart home buyrug'ini ajratib olish.
    So'z ildizlari asosida ishlaydi — "lambani yoqib qo'y", "зажги нижнее",
    "turn the piano light off" kabi tabiiy iboralar ham qabul qilinadi.

    Returns: {"type":"led"|"servo"|"sensor", "room":str, "action":str}
    or None if not a smart home command.
    """
    tl = text.strip()

    # ── Sensor so'rovi ────────────────────────────────────────────────────────
    if _RE_SENSOR.search(tl):
        # Xona aniqlash (sensor uchun odatda "all")
        room = _detect_room(tl) or "all"
        return {"type": "sensor", "room": room, "action": "request"}

    # ── Qurilma so'zi yoki xona nomi bo'lishi shart ───────────────────────────
    room = _detect_room(tl)
    has_device_kw = bool(_RE_DEVICE_KW.search(tl))

    # LED yoki servo harakati
    is_led_on    = bool(_RE_LED_ON.search(tl))
    is_led_off   = bool(_RE_LED_OFF.search(tl))
    is_door_open = bool(_RE_DOOR_OPEN.search(tl))
    is_door_close= bool(_RE_DOOR_CLOSE.search(tl))

    has_action = is_led_on or is_led_off or is_door_open or is_door_close

    # Agar na xona, na qurilma, na harakat so'zi yo'q → smart home emas
    if not (room or has_device_kw) or not has_action:
        return None

    if not room:
        room = "all"

    # ── Servo (eshik) ─────────────────────────────────────────────────────────
    # Eshik iborasi bo'lsa — servo deb qabul qilinadi (LED emas)
    is_door_text = bool(_re.search(
        r"eshik\w*|дверь|двер\w*|\bdoor\b", tl, _re.I))

    if is_door_text or (room == "pastki" and (is_door_open or is_door_close)
                        and not has_device_kw):
        if is_door_open:
            return {"type": "servo", "room": room, "action": "open"}
        if is_door_close:
            return {"type": "servo", "room": room, "action": "close"}

    # ── LED ───────────────────────────────────────────────────────────────────
    # off ni on dan oldin tekshiramiz (chunki "turn off" da "off" aniqroq)
    if is_led_off:
        return {"type": "led", "room": room, "action": "off"}
    if is_led_on:
        return {"type": "led", "room": room, "action": "on"}

    # ── Servo (eshik so'zisiz, faqat och/yop) ─────────────────────────────────
    if is_door_open:
        return {"type": "servo", "room": room, "action": "open"}
    if is_door_close:
        return {"type": "servo", "room": room, "action": "close"}

    return None


def _detect_room(text: str) -> str | None:
    """Matndagi xona/qurilma nomini aniqlaydi."""
    for room_name, pattern in _RE_ROOM.items():
        if pattern.search(text):
            return room_name
    return None


def execute_smart_cmd(cmd: dict) -> str:
    """Buyrug'ni bajarish va foydalanuvchi uchun javob tayyorlash."""
    sh   = get_smart_home()
    lang = "uz"   # caller o'zgartirishi mumkin

    if not sh.is_online():
        return "ESP32 hozir oflayn. Ulanishni tekshiring."

    t      = cmd["type"]
    room   = cmd["room"]
    action = cmd["action"]

    # Xona nomini o'zbekcha aytish
    _room_uz = {
        "pastki":  "pastdagi",  "pianina": "pianina ustidagi",
        "shkaf":   "shkaf ustidagi", "all": "hamma",
    }
    room_name = _room_uz.get(room, room)

    if t == "led":
        sh.led(room, action)
        if action == "on":
            return f"{room_name} chirog'i yoqildi."
        else:
            return f"{room_name} chirog'i o'chirildi."

    elif t == "servo":
        sh.servo(room, action)
        if action == "open":
            return f"{room_name} eshigi ochildi."
        else:
            return f"{room_name} eshigi yopildi."

    elif t == "sensor":
        data = sh.request_sensors()
        if not data or data["temp"] is None:
            return "Sensor ma'lumoti o'qilmadi."
        return (f"Harorat: {data['temp']}°C, "
                f"namlik: {data['hum']}%.")

    return "Buyruq bajarilmadi."
