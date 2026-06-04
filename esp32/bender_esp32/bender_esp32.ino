/*
  Bender Smart Home — ESP32 + FastLED
  =====================================
  WiFi + MQTT orqali Raspberry Pi (Bender AI) bilan bog'lanadi.

  MQTT Topics:
    Buyruqlar (Pi → ESP32):
      bender/cmd/led/{xona}     → "on" | "off" | "toggle"
      bender/cmd/servo/{xona}   → "open" | "close"
      bender/cmd/sensor/request → DHT22 so'rash

    Holat (ESP32 → Pi):
      bender/status/led/{xona}   → "on" | "off"
      bender/status/servo/{xona} → "open" | "closed"
      bender/status/dht22        → {"temp":25.3,"hum":60.1}
      bender/status/online       → "1" (har 30s)

  Kutubxonalar (Arduino Library Manager):
    - PubSubClient (knolleary)
    - FastLED
    - DHT sensor library (Adafruit)
    - Adafruit Unified Sensor
    - ESP32Servo
    - ArduinoJson
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <FastLED.h>
#include <DHT.h>
#include <ESP32Servo.h>
#include <ArduinoJson.h>

// ─── WiFi va MQTT sozlamalar ──────────────────────────────────────────────────
const char* WIFI_SSID   = "WIFI_NOMI";     // <-- o'zgartiring
const char* WIFI_PASS   = "WIFI_PAROLI";   // <-- o'zgartiring
const char* MQTT_SERVER = "baxrom.local";  // Pi hostname (mDNS)
const int   MQTT_PORT   = 1883;
const char* DEVICE_ID   = "bender-esp32";

// ─── FastLED sozlamalar ───────────────────────────────────────────────────────
#define LED_TYPE    WS2812B   // LED chipi: WS2812B, SK6812, WS2811 ...
#define COLOR_ORDER GRB       // Ko'pchilik WS2812B uchun GRB

// Har bir strip uchun LED soni — o'zingiznikiga qarab o'zgartiring
#define NUM_LEDS_PASTKI   30
#define NUM_LEDS_PIANINA  30
#define NUM_LEDS_SHKAF    30

// Data pinlar
#define PIN_LED_PASTKI   33
#define PIN_LED_PIANINA  26
#define PIN_LED_SHKAF    27

// Yongandag ranggi (issiq oq)
#define COLOR_ON  CRGB(255, 200, 120)
#define COLOR_OFF CRGB::Black

// Yorqinlik: 0-255 (150 = ~60%)
#define BRIGHTNESS 150

// ─── LED massivlari ───────────────────────────────────────────────────────────
CRGB leds_pastki [NUM_LEDS_PASTKI ];
CRGB leds_pianina[NUM_LEDS_PIANINA];
CRGB leds_shkaf  [NUM_LEDS_SHKAF  ];

// Tezkor murojaat uchun
CRGB* led_arrays[]   = { leds_pastki, leds_pianina, leds_shkaf };
int   led_counts[]   = { NUM_LEDS_PASTKI, NUM_LEDS_PIANINA, NUM_LEDS_SHKAF };

// ─── DHT22 sensor ─────────────────────────────────────────────────────────────
#define DHT_PIN  14
#define DHT_TYPE DHT22

// ─── Xonalar konfiguratsiyasi ─────────────────────────────────────────────────
struct Room {
  const char* name;
  int  servo_pin;   // -1 = servo yo'q
  bool led_on;
  bool door_open;
};

Room rooms[] = {
  { "pastki",   13, false, false },   // Pastdagi LED(pin33) + eshik servo(pin13)
  { "pianina",  -1, false, false },   // Pianina LED (pin26), servo yo'q
  { "shkaf",    -1, false, false },   // Shkaf LED (pin27), servo yo'q
};
const int NUM_ROOMS = 3;

const int SERVO_OPEN   = 90;
const int SERVO_CLOSED =  0;

// ─── Obyektlar ────────────────────────────────────────────────────────────────
DHT          dht(DHT_PIN, DHT_TYPE);
WiFiClient   wifiClient;
PubSubClient mqtt(wifiClient);
Servo        servos[NUM_ROOMS];

unsigned long lastSensorMs  = 0;
unsigned long lastHeartbeat = 0;
const long SENSOR_INTERVAL    = 10000;
const long HEARTBEAT_INTERVAL = 30000;

// ─── Yordamchi ───────────────────────────────────────────────────────────────
int findRoom(const char* name) {
  for (int i = 0; i < NUM_ROOMS; i++)
    if (strcmp(rooms[i].name, name) == 0) return i;
  return -1;
}

// ─── FastLED: LED yoqish/o'chirish ───────────────────────────────────────────
void setLED(int idx, bool on) {
  if (idx < 0 || idx >= NUM_ROOMS) return;
  rooms[idx].led_on = on;

  fill_solid(led_arrays[idx], led_counts[idx], on ? COLOR_ON : COLOR_OFF);
  FastLED.show();

  char topic[50];
  snprintf(topic, sizeof(topic), "bender/status/led/%s", rooms[idx].name);
  mqtt.publish(topic, on ? "on" : "off", true);
  Serial.printf("[LED] %s → %s\n", rooms[idx].name, on ? "ON" : "OFF");
}

// ─── Servo boshqaruv ──────────────────────────────────────────────────────────
void setServo(int idx, bool open) {
  if (idx < 0 || rooms[idx].servo_pin < 0) return;
  rooms[idx].door_open = open;
  servos[idx].write(open ? SERVO_OPEN : SERVO_CLOSED);

  char topic[50];
  snprintf(topic, sizeof(topic), "bender/status/servo/%s", rooms[idx].name);
  mqtt.publish(topic, open ? "open" : "closed", true);
  Serial.printf("[SERVO] %s → %s\n", rooms[idx].name, open ? "OPEN" : "CLOSED");
}

// ─── DHT22 ────────────────────────────────────────────────────────────────────
void publishSensors() {
  float temp = dht.readTemperature();
  float hum  = dht.readHumidity();

  if (isnan(temp) || isnan(hum)) {
    Serial.println("[DHT22] O'qish xato!");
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

// ─── MQTT callback ────────────────────────────────────────────────────────────
void onMessage(char* topic, byte* payload, unsigned int len) {
  String t   = String(topic);
  String msg = String((char*)payload).substring(0, len);
  msg.trim();
  Serial.printf("[MQTT] %s → %s\n", topic, msg.c_str());

  // LED buyruqlari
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

  // Servo buyruqlari
  else if (t.startsWith("bender/cmd/servo/")) {
    String roomName = t.substring(17);
    int idx = findRoom(roomName.c_str());
    if (idx < 0) return;
    if      (msg == "open")  setServo(idx, true);
    else if (msg == "close") setServo(idx, false);
  }

  // Sensor so'rovi
  else if (t == "bender/cmd/sensor/request") {
    publishSensors();
  }
}

// ─── WiFi ─────────────────────────────────────────────────────────────────────
void connectWiFi() {
  Serial.printf("\n[WiFi] %s ga ulanmoqda", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500); Serial.print(".");
  }
  Serial.printf("\n[WiFi] Ulandi! IP: %s\n", WiFi.localIP().toString().c_str());
}

// ─── MQTT ─────────────────────────────────────────────────────────────────────
void connectMQTT() {
  while (!mqtt.connected()) {
    Serial.printf("[MQTT] %s ga ulanmoqda...", MQTT_SERVER);
    if (mqtt.connect(DEVICE_ID, nullptr, nullptr,
                     "bender/status/online", 0, true, "0")) {
      Serial.println(" OK");
      mqtt.publish("bender/status/online", "1", true);
      mqtt.subscribe("bender/cmd/led/#");
      mqtt.subscribe("bender/cmd/servo/#");
      mqtt.subscribe("bender/cmd/sensor/request");
      Serial.println("[MQTT] Tayyor!");

      // Hozirgi holatlarni yuborish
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

// ─── Setup ────────────────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== Bender ESP32 FastLED Smart Home ===");

  // FastLED initializatsiya
  FastLED.addLeds<LED_TYPE, PIN_LED_PASTKI,  COLOR_ORDER>(leds_pastki,  NUM_LEDS_PASTKI ).setCorrection(TypicalLEDStrip);
  FastLED.addLeds<LED_TYPE, PIN_LED_PIANINA, COLOR_ORDER>(leds_pianina, NUM_LEDS_PIANINA).setCorrection(TypicalLEDStrip);
  FastLED.addLeds<LED_TYPE, PIN_LED_SHKAF,   COLOR_ORDER>(leds_shkaf,   NUM_LEDS_SHKAF  ).setCorrection(TypicalLEDStrip);
  FastLED.setBrightness(BRIGHTNESS);
  FastLED.clear();
  FastLED.show();
  Serial.println("[FastLED] 3 strip tayyor");

  // Servo initializatsiya
  for (int i = 0; i < NUM_ROOMS; i++) {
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

  delay(2000);
  publishSensors();
}

// ─── Loop ─────────────────────────────────────────────────────────────────────
void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[WiFi] Uzildi, qayta ulanmoqda...");
    connectWiFi();
  }
  if (!mqtt.connected()) connectMQTT();
  mqtt.loop();

  unsigned long now = millis();
  if (now - lastSensorMs >= SENSOR_INTERVAL) {
    lastSensorMs = now;
    publishSensors();
  }
  if (now - lastHeartbeat >= HEARTBEAT_INTERVAL) {
    lastHeartbeat = now;
    mqtt.publish("bender/status/online", "1", true);
  }
}
