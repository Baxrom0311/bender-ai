"""
MQTT + ESP32 ulanish testi
==========================
Ishlatish:
  cd /home/baxrom/alisa_ai
  .venv/bin/python esp32/test_mqtt.py

ESP32 ulangan bo'lsa, barcha buyruqlar ishlashi kerak.
"""

import sys, time, json
sys.path.insert(0, "/home/baxrom/alisa_ai")

import paho.mqtt.client as mqtt

BROKER = "localhost"  # Pi o'zida ishlaganda localhost, ESP32 uchun baxrom.local
PORT   = 1883
PREFIX = "bender"

received = {}

def on_connect(client, userdata, flags, rc):
    if rc == 0:
        print("✓ MQTT broker ga ulandi")
        client.subscribe(f"{PREFIX}/status/#")
    else:
        print(f"✗ Ulanish xatosi: rc={rc}")

def on_message(client, userdata, msg):
    topic   = msg.topic
    payload = msg.payload.decode()
    received[topic] = payload
    print(f"  ← {topic}: {payload}")

client = mqtt.Client("bender-test")
client.on_connect = on_connect
client.on_message = on_message

print("=" * 50)
print("Bender ESP32 MQTT Test")
print("=" * 50)

# ── 1. Broker ga ulanish ──────────────────────────────────────────────────────
print("\n[1] MQTT broker tekshirish...")
try:
    client.connect(BROKER, PORT, 60)
    client.loop_start()
    time.sleep(1)
    print("  ✓ Broker ishlayapti")
except Exception as e:
    print(f"  ✗ Broker ulanmadi: {e}")
    print("  → sudo systemctl start mosquitto")
    sys.exit(1)

# ── 2. ESP32 online tekshirish ────────────────────────────────────────────────
print("\n[2] ESP32 onlineми? (3s kutish...)")
time.sleep(3)
online_topic = f"{PREFIX}/status/online"
if received.get(online_topic) == "1":
    print("  ✓ ESP32 online!")
else:
    print("  ✗ ESP32 javob bermadi — WiFi/MQTT sozlamalarini tekshiring")
    print("  → ESP32 Serial Monitor da xabarlarni ko'ring")

# ── 3. DHT22 sensor ───────────────────────────────────────────────────────────
print("\n[3] DHT22 sensor so'rash...")
client.publish(f"{PREFIX}/cmd/sensor/request", "1")
time.sleep(2)
dht_topic = f"{PREFIX}/status/dht22"
if dht_topic in received:
    try:
        data = json.loads(received[dht_topic])
        print(f"  ✓ Harorat: {data['temp']}°C  Namlik: {data['hum']}%")
    except Exception:
        print(f"  ✗ JSON parse xato: {received[dht_topic]}")
else:
    print("  ✗ DHT22 javob bermadi (pin 4 ni tekshiring)")

# ── 4. LED test ───────────────────────────────────────────────────────────────
print("\n[4] LED test (barcha chiroqlar)...")
rooms = ["pastki", "pianina", "shkaf"]
for room in rooms:
    client.publish(f"{PREFIX}/cmd/led/{room}", "on")
    time.sleep(0.3)
time.sleep(1)

for room in rooms:
    topic = f"{PREFIX}/status/led/{room}"
    state = received.get(topic, "?")
    icon  = "✓" if state == "on" else "✗"
    print(f"  {icon} {room}: {state}")

# O'chirish
for room in rooms:
    client.publish(f"{PREFIX}/cmd/led/{room}", "off")
time.sleep(0.5)
print("  LED lar o'chirildi")

# ── 5. Servo test ─────────────────────────────────────────────────────────────
print("\n[5] Servo test (pastki eshik, pin 13)...")
client.publish(f"{PREFIX}/cmd/servo/pastki", "open")
time.sleep(1.5)
state = received.get(f"{PREFIX}/status/servo/pastki", "?")
print(f"  {'✓' if state == 'open' else '✗'} pastki eshik: {state}")

client.publish(f"{PREFIX}/cmd/servo/pastki", "close")
time.sleep(1)
print("  Servo yopildi")

# ── 6. parse_smart_home_cmd test ─────────────────────────────────────────────
print("\n[6] Voice command parse testi...")
sys.path.insert(0, "/home/baxrom/alisa_ai/v2")
from smart_home import parse_smart_home_cmd

voice_tests = [
    # ── O'zbek ────────────────────────────────────────────────────────────────
    ("pastdagi chiroqni yoq",          {"type": "led",   "room": "pastki",  "action": "on"}),
    ("pastki chiroqni o'chir",         {"type": "led",   "room": "pastki",  "action": "off"}),
    ("pianina ustidagi chiroqni yoq",  {"type": "led",   "room": "pianina", "action": "on"}),
    ("shkaf ustidagi chiroqni o'chir", {"type": "led",   "room": "shkaf",   "action": "off"}),
    ("eshikni och",                    {"type": "servo", "room": "pastki",  "action": "open"}),
    ("eshikni yop",                    {"type": "servo", "room": "pastki",  "action": "close"}),
    ("harorat necha daraja",           {"type": "sensor","room": "all",     "action": "request"}),
    ("hamma chiroqni yoq",             {"type": "led",   "room": "all",     "action": "on"}),
    # ── Rus ───────────────────────────────────────────────────────────────────
    ("включи нижний свет",             {"type": "led",   "room": "pastki",  "action": "on"}),
    ("выключи свет у пианино",         {"type": "led",   "room": "pianina", "action": "off"}),
    ("включи свет у шкафа",            {"type": "led",   "room": "shkaf",   "action": "on"}),
    ("открой дверь",                   {"type": "servo", "room": "pastki",  "action": "open"}),
    ("закрой дверь",                   {"type": "servo", "room": "pastki",  "action": "close"}),
    ("какая температура",              {"type": "sensor","room": "all",     "action": "request"}),
    # ── English ───────────────────────────────────────────────────────────────
    ("turn on bottom light",           {"type": "led",   "room": "pastki",  "action": "on"}),
    ("turn off piano light",           {"type": "led",   "room": "pianina", "action": "off"}),
    ("turn on cabinet light",          {"type": "led",   "room": "shkaf",   "action": "on"}),
    ("open door",                      {"type": "servo", "room": "pastki",  "action": "open"}),
    ("close door",                     {"type": "servo", "room": "pastki",  "action": "close"}),
    ("what is the temperature",        {"type": "sensor","room": "all",     "action": "request"}),
    ("turn on all lights",             {"type": "led",   "room": "all",     "action": "on"}),
]

ok = 0
for text, expected in voice_tests:
    result = parse_smart_home_cmd(text)
    if result == expected:
        print(f"  ✓ '{text}'")
        ok += 1
    else:
        print(f"  ✗ '{text}'")
        print(f"    Kutilgan: {expected}")
        print(f"    Natija:   {result}")

print(f"\n  {ok}/{len(voice_tests)} test o'tdi")

# ── Yakunlash ─────────────────────────────────────────────────────────────────
print("\n" + "=" * 50)
print("Test tugadi")
client.loop_stop()
client.disconnect()
