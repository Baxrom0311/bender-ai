/*
  Bender Smart Home — ESP32
  ========================
  WiFi + MQTT orqali Raspberry Pi (Bender AI) bilan bog'lanadi.

  MQTT Topics:
    Buyruqlar (Pi → ESP32):
      bender/cmd/led/{xona}    → "on" | "off" | "toggle"
      bender/cmd/servo/{xona}  → "open" | "close"
      bender/cmd/all/led       → "on" | "off"

    Holat (ESP32 → Pi):
      bender/status/led/{xona}  → "on" | "off"
      bender/status/dht22       → {"temp":25.3,"hum":60.1,"room":"living"}
      bender/status/online      → "1" (har 30s)
      bender/status/servo/{xona}→ "open" | "closed"

  Kutubxonalar (Arduino Library Manager):
    - PubSubClient (knolleary)
    - DHT sensor library (Adafruit)
    - ESP32Servo
    - ArduinoJson
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <DHT.h>
#include <ESP32Servo.h>
#include <ArduinoJson.h>

// ─── WiFi va MQTT sozlamalar ──────────────────────────────────────────────────
const char* WIFI_SSID   = "WIFI_NOMI";          // <-- o'zgartiring
const char* WIFI_PASS   = "WIFI_PAROLI";         // <-- o'zgartiring
const char* MQTT_SERVER = "baxrom.local";         // Pi hostname (mDNS — IP o'zgarmaydi)
const int   MQTT_PORT   = 1883;
const char* DEVICE_ID   = "bender-esp32";

// ─── DHT22 sensor ────────────────────────────────────────────────────────────
#define DHT_PIN   14
#define DHT_TYPE  DHT22

// ─── Qurilmalar konfiguratsiyasi ──────────────────────────────────────────────
//  name      : MQTT topic da ishlatiladi (kichik harf)
//  led_pin   : LED yoki relay pini (-1 = yo'q)
//  servo_pin : Servo pini (-1 = yo'q)
//
//  Haqiqiy pinlar:
//    pastki  → LED:33  Servo:13  (pastdagi chiroq + eshik)
//    pianina → LED:26  Servo:-1  (pianina ustidagi chiroq)
//    shkaf   → LED:27  Servo:-1  (shkaf ustidagi chiroq)
//    DHT22   → PIN:14

struct Room {
  const char* name;
  int  led_pin;
  int  servo_pin;
  bool led_on;
  bool door_open;
};

Room rooms[] = {
  { "pastki",   33,  13, false, false },   // Pastdagi LED + eshik servo
  { "pianina",  26,  -1, false, false },   // Pianina ustidagi LED
  { "shkaf",    27,  -1, false, false },   // Shkaf ustidagi LED
};
const int NUM_ROOMS = 3;

// Servo open/close burchaklari
const int SERVO_OPEN   = 90;
const int SERVO_CLOSED =  0;

// ─── Obyektlar ────────────────────────────────────────────────────────────────
DHT       dht(DHT_PIN, DHT_TYPE);
WiFiClient   wifiClient;
PubSubClient mqtt(wifiClient);
Servo        servos[NUM_ROOMS];

unsigned long lastSensorMs  = 0;
unsigned long lastHeartbeat = 0;
const long SENSOR_INTERVAL  = 10000;   // 10s
const long HEARTBEAT_INTERVAL = 30000; // 30s

// ─── Yordamchi: xona indeksini topish ────────────────────────────────────────
int findRoom(const char* name) {
  for (int i = 0; i < NUM_ROOMS; i++) {
    if (strcmp(rooms[i].name, name) == 0) return i;
  }
  return -1;
}

// ─── LED boshqaruv ───────────────────────────────────────────────────────────
void setLED(int idx, bool on) {
  if (idx < 0 || rooms[idx].led_pin < 0) return;
  rooms[idx].led_on = on;
  digitalWrite(rooms[idx].led_pin, on ? HIGH : LOW);

  // Holat yuborish
  char topic[50];
  snprintf(topic, sizeof(topic), "bender/status/led/%s", rooms[idx].name);
  mqtt.publish(topic, on ? "on" : "off", true);  // retained=true
}

// ─── Servo boshqaruv ─────────────────────────────────────────────────────────
void setServo(int idx, bool open) {
  if (idx < 0 || rooms[idx].servo_pin < 0) return;
  rooms[idx].door_open = open;
  servos[idx].write(open ? SERVO_OPEN : SERVO_CLOSED);

  char topic[50];
  snprintf(topic, sizeof(topic), "bender/status/servo/%s", rooms[idx].name);
  mqtt.publish(topic, open ? "open" : "closed", true);
}

// ─── DHT22 ma'lumotlarini yuborish ───────────────────────────────────────────
void publishSensors() {
  float temp = dht.readTemperature();
  float hum  = dht.readHumidity();

  if (isnan(temp) || isnan(hum)) {
    mqtt.publish("bender/status/dht22/error", "read_failed");
    return;
  }

  StaticJsonDocument<128> doc;
  doc["temp"] = round(temp * 10) / 10.0;
  doc["hum"]  = round(hum  * 10) / 10.0;

  char buf[128];
  serializeJson(doc, buf);
  mqtt.publish("bender/status/dht22", buf, true);

  Serial.printf("[DHT22] %.1f°C  %.1f%%\n", temp, hum);
}

// ─── MQTT callback: Pi dan buyruq keldi ──────────────────────────────────────
void onMessage(char* topic, byte* payload, unsigned int len) {
  String t   = String(topic);
  String msg = String((char*)payload).substring(0, len);
  msg.trim();

  Serial.printf("[MQTT] %s → %s\n", topic, msg.c_str());

  // bender/cmd/led/{xona}
  if (t.startsWith("bender/cmd/led/")) {
    String roomName = t.substring(15);

    if (roomName == "all") {
      bool on = (msg == "on");
      for (int i = 0; i < NUM_ROOMS; i++) setLED(i, on);
      return;
    }

    int idx = findRoom(roomName.c_str());
    if (idx < 0) return;

    if      (msg == "on")     setLED(idx, true);
    else if (msg == "off")    setLED(idx, false);
    else if (msg == "toggle") setLED(idx, !rooms[idx].led_on);
  }

  // bender/cmd/servo/{xona}
  else if (t.startsWith("bender/cmd/servo/")) {
    String roomName = t.substring(17);
    int idx = findRoom(roomName.c_str());
    if (idx < 0) return;

    if      (msg == "open")  setServo(idx, true);
    else if (msg == "close") setServo(idx, false);
  }

  // bender/cmd/sensor/request → darhol o'qish
  else if (t == "bender/cmd/sensor/request") {
    publishSensors();
  }
}

// ─── WiFi ulanish ────────────────────────────────────────────────────────────
void connectWiFi() {
  Serial.printf("\n[WiFi] %s ga ulanmoqda", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.printf("\n[WiFi] Ulandi! IP: %s\n", WiFi.localIP().toString().c_str());
}

// ─── MQTT ulanish ────────────────────────────────────────────────────────────
void connectMQTT() {
  while (!mqtt.connected()) {
    Serial.printf("[MQTT] %s ga ulanmoqda...", MQTT_SERVER);
    if (mqtt.connect(DEVICE_ID, nullptr, nullptr,
                     "bender/status/online", 0, true, "0")) {
      Serial.println(" OK");
      mqtt.publish("bender/status/online", "1", true);

      // Barcha kerakli topiclar ga obuna
      mqtt.subscribe("bender/cmd/led/#");
      mqtt.subscribe("bender/cmd/servo/#");
      mqtt.subscribe("bender/cmd/sensor/request");

      Serial.println("[MQTT] Subscribed: bender/cmd/#");

      // Hozirgi holatlarni yuborish (retained)
      for (int i = 0; i < NUM_ROOMS; i++) {
        char topic[50];
        snprintf(topic, sizeof(topic), "bender/status/led/%s", rooms[i].name);
        mqtt.publish(topic, rooms[i].led_on ? "on" : "off", true);
      }
    } else {
      Serial.printf(" XATO (rc=%d), 3s kutish\n", mqtt.state());
      delay(3000);
    }
  }
}

// ─── Setup ───────────────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== Bender ESP32 Smart Home ===");

  // Pinlar
  for (int i = 0; i < NUM_ROOMS; i++) {
    if (rooms[i].led_pin >= 0) {
      pinMode(rooms[i].led_pin, OUTPUT);
      digitalWrite(rooms[i].led_pin, LOW);
    }
    if (rooms[i].servo_pin >= 0) {
      servos[i].attach(rooms[i].servo_pin);
      servos[i].write(SERVO_CLOSED);
      delay(100);
    }
  }

  dht.begin();
  connectWiFi();

  mqtt.setServer(MQTT_SERVER, MQTT_PORT);
  mqtt.setCallback(onMessage);
  mqtt.setBufferSize(512);
  connectMQTT();

  // Birinchi sensor o'qish
  delay(2000);
  publishSensors();
}

// ─── Loop ─────────────────────────────────────────────────────────────────────
void loop() {
  // WiFi uzilsa qayta ulan
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WiFi] Uzildi, qayta ulanmoqda...");
    connectWiFi();
  }

  // MQTT uzilsa qayta ulan
  if (!mqtt.connected()) {
    connectMQTT();
  }
  mqtt.loop();

  unsigned long now = millis();

  // Sensor ma'lumotlarini yuborish
  if (now - lastSensorMs >= SENSOR_INTERVAL) {
    lastSensorMs = now;
    publishSensors();
  }

  // Heartbeat
  if (now - lastHeartbeat >= HEARTBEAT_INTERVAL) {
    lastHeartbeat = now;
    mqtt.publish("bender/status/online", "1", true);
  }
}
