#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <MQTT.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include "config.h"

#define TEMP_PIN       21
#define TURBIDITY_PIN  35
#define SERVO_PIN      18
#define BUTTON_PIN     4
#define LED_PIN        2

#if MQTT_USE_TLS
WiFiClientSecure net;
#else
WiFiClient net;
#endif
MQTTClient mqtt(512);
Servo servo;
OneWire oneWire(TEMP_PIN);
DallasTemperature sensors(&oneWire);

char tTelemetry[80], tStatus[80], tEvent[80], tAck[80], tFeed[80];

// ---------- Pakan ----------
enum FeedSrc { SRC_NONE, SRC_SCHEDULE, SRC_CMD, SRC_MANUAL };
const char* SRC_NAME[] = {"none", "schedule", "cmd", "manual"};
FeedSrc feedSrc = SRC_NONE;
unsigned long feedStart = 0, feedDuration = 0, lastFeedEnd = 0;
bool feeding() { return feedSrc != SRC_NONE; }

// ---------- Alert ----------
enum { A_TEMP_HIGH = 1, A_TEMP_LOW = 2, A_TURB_HIGH = 4, A_SENSOR = 8 };
uint8_t alertMask = 0;

// ---------- State ----------
uint32_t seq = 0;
unsigned long lastTel = 0, lastMqttTry = 0;
bool btnState = HIGH, btnLast = HIGH;
unsigned long btnT = 0;
String pendingCmd;
volatile bool hasCmd = false;
char seen[8][32];
uint8_t seenIdx = 0;

float r1(float x) { return roundf(x * 10.0f) / 10.0f; }

bool publishDoc(const char* topic, JsonDocument& doc, bool retained, int qos) {
  char buf[320];
  size_t n = serializeJson(doc, buf, sizeof(buf));
  if (!mqtt.connected()) return false;
  return mqtt.publish(topic, buf, (int)n, retained, qos);
}

// ---------- Event ----------
void eventAlert(const char* code, float value) {
  StaticJsonDocument<160> d;
  d["type"] = "alert";
  d["code"] = code;
  d["value"] = value;  // NaN -> null
  d["uptime_ms"] = millis();
  publishDoc(tEvent, d, false, 1);
}

void eventFeedDone(FeedSrc src, unsigned long dur) {
  StaticJsonDocument<160> d;
  d["type"] = "feed_done";
  d["source"] = SRC_NAME[src];
  d["duration_ms"] = dur;
  d["uptime_ms"] = millis();
  publishDoc(tEvent, d, false, 1);
}

// ---------- Kontrol pakan ----------
void startFeed(FeedSrc src, unsigned long dur) {
  if (feeding()) return;
  feedSrc = src;
  feedStart = millis();
  feedDuration = dur;
  servo.write(90);
  Serial.printf("Pakan BUKA (%s)\n", SRC_NAME[src]);
}

void stopFeed() {
  unsigned long dur = millis() - feedStart;
  FeedSrc src = feedSrc;
  servo.write(0);
  feedSrc = SRC_NONE;
  lastFeedEnd = millis();
  Serial.printf("Pakan TUTUP (%s, %lu ms)\n", SRC_NAME[src], dur);
  eventFeedDone(src, dur);
}

// ---------- Perintah cmd/feed ----------
bool alreadySeen(const char* id) {
  for (uint8_t i = 0; i < 8; i++)
    if (strcmp(seen[i], id) == 0) return true;
  return false;
}

void remember(const char* id) {
  strlcpy(seen[seenIdx], id, sizeof(seen[0]));
  seenIdx = (seenIdx + 1) % 8;
}

void sendAck(const char* id, bool ok, const char* err) {
  StaticJsonDocument<128> d;
  d["cmd_id"] = id;
  d["ok"] = ok;
  d["error"] = err;  // nullptr -> null
  publishDoc(tAck, d, false, 1);
}

void handleCmd() {
  StaticJsonDocument<128> d;
  if (deserializeJson(d, pendingCmd)) return;  // payload rusak: abaikan
  const char* id = d["cmd_id"] | "";
  long dur = d["duration_ms"] | 0;
  if (!*id || alreadySeen(id)) return;
  remember(id);
  if (dur < 500 || dur > 10000) { sendAck(id, false, "duration_out_of_range"); return; }
  if (feeding())                { sendAck(id, false, "busy"); return; }
  startFeed(SRC_CMD, (unsigned long)dur);
  sendAck(id, true, nullptr);
}

void onMqttMessage(String& topic, String& payload) {
  // Jangan publish di dalam callback: simpan, proses di loop()
  if (topic == tFeed) { pendingCmd = payload; hasCmd = true; }
}

// ---------- Koneksi ----------
void ensureConnections() {
  if (WiFi.status() != WL_CONNECTED) return;  // auto-reconnect oleh WiFi stack
  if (mqtt.connected() || millis() - lastMqttTry < 5000) return;
  lastMqttTry = millis();

  mqtt.setWill(tStatus, "{\"state\":\"offline\"}", true, 1);  // LWT
  if (mqtt.connect(DEVICE_ID, MQTT_USER, MQTT_PASS)) {
    mqtt.subscribe(tFeed, 1);
    StaticJsonDocument<128> d;
    d["state"] = "online";
    d["fw"] = FW_VERSION;
    d["ip"] = WiFi.localIP().toString();
    publishDoc(tStatus, d, true, 1);
    Serial.println("MQTT terhubung");
  } else {
    Serial.printf("MQTT gagal, err=%d\n", (int)mqtt.lastError());
  }
}

// ---------- Alert ----------
void evaluateAlerts(bool sensorOk, float t, float ntu) {
  uint8_t m = 0;
  if (!sensorOk) m |= A_SENSOR;
  else {
    if (t > TEMP_HIGH_C) m |= A_TEMP_HIGH;
    if (t < TEMP_LOW_C)  m |= A_TEMP_LOW;
  }
  if (ntu > TURB_HIGH_NTU) m |= A_TURB_HIGH;

  uint8_t added = m & ~alertMask;  // event hanya saat kondisi baru muncul
  if (added & A_TEMP_HIGH) eventAlert("TEMP_HIGH", r1(t));
  if (added & A_TEMP_LOW)  eventAlert("TEMP_LOW", r1(t));
  if (added & A_TURB_HIGH) eventAlert("TURB_HIGH", r1(ntu));
  if (added & A_SENSOR)    eventAlert("SENSOR_ERR", NAN);
  alertMask = m;
  digitalWrite(LED_PIN, m ? HIGH : LOW);
}

void setup() {
  Serial.begin(115200);
  pinMode(TURBIDITY_PIN, INPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(LED_PIN, OUTPUT);
  servo.attach(SERVO_PIN);
  servo.write(0);

  sensors.begin();
  sensors.setWaitForConversion(false);
  sensors.requestTemperatures();

  snprintf(tTelemetry, sizeof(tTelemetry), "smartaqua/v1/%s/telemetry", DEVICE_ID);
  snprintf(tStatus,    sizeof(tStatus),    "smartaqua/v1/%s/status", DEVICE_ID);
  snprintf(tEvent,     sizeof(tEvent),     "smartaqua/v1/%s/event", DEVICE_ID);
  snprintf(tAck,       sizeof(tAck),       "smartaqua/v1/%s/cmd/ack", DEVICE_ID);
  snprintf(tFeed,      sizeof(tFeed),      "smartaqua/v1/%s/cmd/feed", DEVICE_ID);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS, WIFI_CHANNEL);

#if MQTT_USE_TLS
  net.setInsecure();  // simulasi saja; produksi: net.setCACert(...)
#endif
  mqtt.begin(MQTT_HOST, MQTT_PORT, net);
  mqtt.setOptions(30, true, 5000);  // keepalive 30 s, clean session, timeout 5 s
  mqtt.onMessage(onMqttMessage);

  Serial.println("Smart Aqua " FW_VERSION " mulai");
}

void loop() {
  unsigned long now = millis();
  mqtt.loop();
  delay(10);
  ensureConnections();

  if (hasCmd) { hasCmd = false; handleCmd(); }

  // Tombol manual (debounce 50 ms): buka selama ditekan
  bool r = digitalRead(BUTTON_PIN);
  if (r != btnLast) btnT = now;
  if (now - btnT > 50 && r != btnState) {
    btnState = r;
    if (btnState == LOW) startFeed(SRC_MANUAL, 0);
    else if (feedSrc == SRC_MANUAL) stopFeed();
  }
  btnLast = r;

  // Pakan terjadwal / perintah: tutup setelah durasi habis
  if (feeding() && feedSrc != SRC_MANUAL && now - feedStart >= feedDuration) stopFeed();
  if (!feeding() && now - lastFeedEnd >= FEED_INTERVAL_MS) startFeed(SRC_SCHEDULE, FEED_OPEN_MS);

  // Telemetri. seq naik walau MQTT putus, jadi gap seq = data hilang.
  if (now - lastTel >= TELEMETRY_MS) {
    lastTel = now;
    seq++;

    float t = sensors.getTempCByIndex(0);
    sensors.requestTemperatures();
    bool sensorOk = (t != DEVICE_DISCONNECTED_C);
    float ntu = analogRead(TURBIDITY_PIN) / 4095.0f * 1000.0f;

    evaluateAlerts(sensorOk, t, ntu);

    StaticJsonDocument<320> d;
    d["device_id"] = DEVICE_ID;
    d["seq"] = seq;
    d["uptime_ms"] = now;
    if (sensorOk) d["temperature_c"] = r1(t);
    else d["temperature_c"] = serialized("null");
    d["turbidity_ntu"] = r1(ntu);
    d["alert"] = alertMask != 0;
    d["feeding_active"] = feeding();
    d["fw"] = FW_VERSION;

    serializeJson(d, Serial);
    Serial.println();
    publishDoc(tTelemetry, d, false, 0);
  }
}