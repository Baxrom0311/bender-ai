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

# Qurilma nomlari — uz/ru/en → MQTT nom
_ROOM_NAMES = {
    # O'zbek
    "pastki":    "pastki", "pastdagi":   "pastki", "past":       "pastki",
    "eshik":     "pastki", "eshikni":    "pastki", "eshikdan":   "pastki",
    "pianina":   "pianina","royal":      "pianina","pianinada":  "pianina",
    "shkaf":     "shkaf",  "shkafcha":   "shkaf",  "shkafda":    "shkaf",
    "hamma":     "all",    "barchasi":   "all",    "hammasi":    "all",
    "hammasini": "all",    "bor":        "all",
    # Rus
    "нижний":    "pastki", "нижнего":    "pastki", "нижнем":     "pastki",
    "дверь":     "pastki", "дверью":     "pastki", "двери":      "pastki",
    "пианино":   "pianina","пианине":    "pianina","пианины":    "pianina",
    "шкаф":      "shkaf",  "шкафа":      "shkaf",  "шкафе":      "shkaf",
    "все":       "all",    "везде":      "all",    "всё":        "all",
    # English
    "bottom":    "pastki", "lower":      "pastki", "floor":      "pastki",
    "door":      "pastki",
    "piano":     "pianina",
    "cabinet":   "shkaf",  "shelf":      "shkaf",  "wardrobe":   "shkaf",
    "all":       "all",    "everywhere": "all",    "every":      "all",
}

_LED_ON  = {
    # uz
    "yoq", "yoqib", "yonsin", "yondir", "yondirish", "yoritish", "yoqilsin",
    # ru
    "включи", "включить", "включай", "зажги", "зажечь",
    # en
    "on",
}
_LED_OFF = {
    # uz
    "o'chir", "o'chirib", "o'chirish", "o'chirilsin", "o'chirgin",
    # ru
    "выключи", "выключить", "выключай", "погаси", "потуши",
    # en
    "off", "disable",
}
_DOOR_OPEN  = {
    # uz
    "och", "ochib", "ochish", "ochin", "ochiq",
    # ru
    "открой", "открыть", "открывай",
    # en
    "open",
}
_DOOR_CLOSE = {
    # uz
    "yop", "yopib", "yopish", "yopsin", "yopiq",
    # ru
    "закрой", "закрыть", "закрывай",
    # en
    "close", "shut",
}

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
    sensor_kw = {
        # uz
        "harorat", "namlik", "temperatura", "issiqlik", "sovuq",
        # ru
        "температура", "влажность", "температуру", "климат",
        # en
        "temperature", "humidity", "temp", "heat", "weather",
    }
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
