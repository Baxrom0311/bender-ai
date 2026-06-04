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

# Xona nomlari (ESP32 konfiguratsiyasi bilan bir xil bo'lishi shart)
ROOMS = ["living", "kitchen", "bedroom", "bathroom"]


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

        self._client = mqtt_client.Client(client_id="bender-pi")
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

# Xona nomlari — uz/ru/en → MQTT nom
_ROOM_NAMES = {
    # O'zbek
    "mehmonxona": "living",  "qabulxona": "living",   "zal": "living",
    "oshxona":    "kitchen", "kuxnya":    "kitchen",
    "yotoqxona":  "bedroom", "xona":      "bedroom",
    "hammom":     "bathroom","tualet":    "bathroom",
    "hamma":      "all",     "barchasi":  "all",
    # Rus
    "гостиная":   "living",  "зал":       "living",
    "кухня":      "kitchen", "кухне":     "kitchen",
    "спальня":    "bedroom", "спальне":   "bedroom",
    "ванная":     "bathroom","туалет":    "bathroom",
    "все":        "all",     "везде":     "all",
    # English
    "living":     "living",  "lounge":    "living",
    "kitchen":    "kitchen",
    "bedroom":    "bedroom", "room":      "bedroom",
    "bathroom":   "bathroom","toilet":    "bathroom",
    "all":        "all",     "everywhere":"all",
}

_LED_ON  = {"yoq", "yoqib", "yonsin", "yondirish", "yoritish",
            "включи", "включить", "зажги", "on", "turn on", "light on"}
_LED_OFF = {"o'chir", "o'chirib", "o'chirish", "söndür",
            "выключи", "выключить", "погаси", "off", "turn off", "light off"}
_DOOR_OPEN  = {"och", "ochib", "ochish", "открой", "открыть", "open"}
_DOOR_CLOSE = {"yop", "yopib", "yopish", "закрой", "закрыть", "close"}

import re as _re

def parse_smart_home_cmd(text: str) -> dict | None:
    """
    Ovoz matnidan smart home buyrug'ini ajratib olish.
    Returns: {"type":"led"|"servo"|"sensor", "room":str, "action":str}
    or None if not a smart home command.
    """
    tl = text.lower()
    words = _re.findall(r"[\w']+", tl)

    # Xona aniqlash
    room = None
    for w in words:
        if w in _ROOM_NAMES:
            room = _ROOM_NAMES[w]
            break
    if not room:
        room = "all"

    # Sensor so'rovi
    sensor_kw = {"harorat", "namlik", "temperatura", "temp", "humidity",
                 "температура", "влажность", "иссиклик", "намлик"}
    if any(w in sensor_kw for w in words):
        return {"type": "sensor", "room": room, "action": "request"}

    # LED
    if any(w in _LED_ON for w in words):
        return {"type": "led", "room": room, "action": "on"}
    if any(w in _LED_OFF for w in words):
        return {"type": "led", "room": room, "action": "off"}

    # Servo
    if any(w in _DOOR_OPEN for w in words):
        return {"type": "servo", "room": room, "action": "open"}
    if any(w in _DOOR_CLOSE for w in words):
        return {"type": "servo", "room": room, "action": "close"}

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
        "living": "mehmonxona", "kitchen": "oshxona",
        "bedroom": "yotoqxona", "bathroom": "hammom", "all": "hamma xona",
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
