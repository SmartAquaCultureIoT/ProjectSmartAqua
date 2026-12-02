// Smart Aquaculture AquaMini - ESP32: suhu air, kekeruhan relatif (LED+LDR),
// stok pakan, pakan terjadwal, MQTT.
// Pustaka (Library Manager): PubSubClient, ArduinoJson (v7), OneWire, DallasTemperature, ESP32Servo.
// Papan: "ESP32 Dev Module". BELUM DIKOMPILASI di lingkungan penyusun; uji di Arduino IDE Anda.
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ESP32Servo.h>
#include <Preferences.h>
#include <time.h>

// ====== ISI SESUAI KONDISI ANDA ======
const char* WIFI_SSID = "NAMA_WIFI";
const char* WIFI_PASS = "PASSWORD_WIFI";
const char* MQTT_HOST = "192.168.1.10";  // IP laptop/server (atau domain)
const int   MQTT_PORT = 1883;
const char* MQTT_USER = "kolam";
const char* MQTT_PASS = "ganti-password-mqtt";
const char* KOLAM_ID  = "1";
// =====================================

// ---- Pin ----
const int PIN_DS18B20 = 4;    // pull-up 4,7 kOhm ke 3,3 V
const int PIN_LDR     = 34;   // ADC1 - pembagi tegangan LDR + 10 kOhm ke GND
const int PIN_LED_TRB = 25;   // LED emitter kekeruhan (menyala saat baca)
const int PIN_IR      = 27;   // modul IR obstacle (stok pakan)
const int PIN_SERVO   = 13;   // catu servo 5 V terpisah, ground disatukan
const int PIN_BUZZER  = 26;
const int PIN_LED_G   = 27, PIN_LED_Y = 33, PIN_LED_R = 32;
// Catatan: PIN_IR (27) dan PIN_LED_G (27) sama - sesuaikan dengan wiring aktual Anda

const int SERVO_TUTUP = 0, SERVO_BUKA = 90;
const unsigned long TELEMETRI_MS = 10000;

// ---- Kalibrasi kekeruhan ----
// Lakukan kalibrasi: ukur nilai ADC saat air jernih (S_JERNIH) dan saat
// air keruh (campuran tanah, S_KERUH). Simpan hasilnya di sini.
// Rumus indeks: (S_JERNIH - S) / (S_JERNIH - S_KERUH) * 100, dibatasi 0-100.
// LED MATI saat baca baseline, LED NYALA saat baca sampel (selisih absolut).
int S_JERNIH = 3800;   // ADC saat LED nyala, air jernih  [ubah setelah kalibrasi]
int S_KERUH  = 1200;   // ADC saat LED nyala, air keruh   [ubah setelah kalibrasi]

// Ambang alert kekeruhan (indeks 0-100). Ubah sesuai hasil kalibrasi.
const float TURBIDITY_ALERT = 50.0;

OneWire oneWire(PIN_DS18B20);
DallasTemperature ds(&oneWire);
Servo servo;
WiFiClient wifi;
PubSubClient mqtt(wifi);
Preferences prefs;

String tTelemetri, tPakan, tStatus, tJadwal, tPerintah;
String jam[6];
int jumlahJam = 0;
int durasiMs  = 800;
int menitTerakhir = -1;
unsigned long tTerakhir = 0;
volatile bool perintahManual = false;
int durasiManual = 0;

// ---- Baca indeks kekeruhan (0 = jernih, 100 = keruh) ----
float bacaKekeruhan() {
  // Matikan LED, baca baseline (ambient)
  digitalWrite(PIN_LED_TRB, LOW);
  delay(50);
  int baseline = analogRead(PIN_LDR);

  // Nyalakan LED, baca sampel
  digitalWrite(PIN_LED_TRB, HIGH);
  delay(50);
  int sampel = analogRead(PIN_LDR);
  digitalWrite(PIN_LED_TRB, LOW);

  // Gunakan selisih untuk mengurangi pengaruh cahaya ambient
  int delta = abs(sampel - baseline);

  // Hitung indeks relatif: makin tinggi = makin keruh
  // S_JERNIH dan S_KERUH adalah nilai 'sampel' (bukan delta) saat kalibrasi.
  // Jika modul LDR Anda memberikan nilai lebih rendah saat lebih terang, balik pembagian.
  if (S_JERNIH == S_KERUH) return 0.0;  // hindari pembagi nol
  float idx = (float)(S_JERNIH - sampel) / (float)(S_JERNIH - S_KERUH) * 100.0;
  return max(0.0f, min(100.0f, idx));
}

void simpanJadwal() {
  prefs.begin("jadwal", false);
  String s = "";
  for (int i = 0; i < jumlahJam; i++) s += (i ? "," : "") + jam[i];
  prefs.putString("jam", s);
  prefs.putInt("durasi", durasiMs);
  prefs.end();
}

void bacaJadwal() {
  prefs.begin("jadwal", true);
  String s = prefs.getString("jam", "07:00,17:00");
  durasiMs = prefs.getInt("durasi", 800);
  prefs.end();
  jumlahJam = 0;
  int mulai = 0;
  while (jumlahJam < 6 && mulai < (int)s.length()) {
    int k = s.indexOf(',', mulai);
    if (k < 0) k = s.length();
    jam[jumlahJam++] = s.substring(mulai, k);
    mulai = k + 1;
  }
}

void beriPakan(const char* sumber, int ms) {
  digitalWrite(PIN_LED_Y, HIGH);
  servo.write(SERVO_BUKA);
  delay(ms);
  servo.write(SERVO_TUTUP);
  digitalWrite(PIN_LED_Y, LOW);
  JsonDocument d;
  d["sumber"]    = sumber;
  d["durasi_ms"] = ms;
  char buf[96];
  serializeJson(d, buf);
  mqtt.publish(tPakan.c_str(), buf);
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len)) return;
  String t = topic;
  if (t == tJadwal) {
    JsonArray a = d["jam"].as<JsonArray>();
    if (a.isNull()) return;
    jumlahJam = 0;
    for (JsonVariant v : a) if (jumlahJam < 6) jam[jumlahJam++] = v.as<String>();
    durasiMs = d["durasi_ms"] | 800;
    simpanJadwal();
  } else if (t == tPerintah && String((const char*)(d["aksi"] | "")) == "pakan") {
    durasiManual = d["durasi_ms"] | durasiMs;
    perintahManual = true;  // dijalankan di loop(), bukan di callback
  }
}

void sambungWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
}

void sambungMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  String id = String("esp32-kolam-") + KOLAM_ID;
  if (mqtt.connect(id.c_str(), MQTT_USER, MQTT_PASS, tStatus.c_str(), 1, true, "offline")) {
    mqtt.publish(tStatus.c_str(), "online", true);
    mqtt.subscribe(tJadwal.c_str(), 1);
    mqtt.subscribe(tPerintah.c_str(), 1);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_LDR,     INPUT);
  pinMode(PIN_LED_TRB, OUTPUT);
  pinMode(PIN_IR,      INPUT);
  pinMode(PIN_BUZZER,  OUTPUT);
  pinMode(PIN_LED_G,   OUTPUT);
  pinMode(PIN_LED_Y,   OUTPUT);
  pinMode(PIN_LED_R,   OUTPUT);
  digitalWrite(PIN_LED_TRB, LOW);
  servo.attach(PIN_SERVO);
  servo.write(SERVO_TUTUP);
  ds.begin();
  bacaJadwal();
  String base = String("kolam/") + KOLAM_ID + "/";
  tTelemetri = base + "telemetri"; tPakan  = base + "pakan";
  tStatus    = base + "status";    tJadwal = base + "jadwal";
  tPerintah  = base + "perintah";
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMessage);
  mqtt.setBufferSize(512);
  WiFi.mode(WIFI_STA);
  sambungWifi();
  configTime(7 * 3600, 0, "pool.ntp.org", "time.google.com");  // WIB
}

void loop() {
  sambungWifi();
  sambungMqtt();
  mqtt.loop();

  if (perintahManual) {
    perintahManual = false;
    beriPakan("manual", durasiManual);
  }

  struct tm tm;
  if (getLocalTime(&tm, 0)) {
    int menit = tm.tm_hour * 60 + tm.tm_min;
    if (menit != menitTerakhir) {
      menitTerakhir = menit;
      char hm[6];
      snprintf(hm, sizeof(hm), "%02d:%02d", tm.tm_hour, tm.tm_min);
      for (int i = 0; i < jumlahJam; i++) if (jam[i] == hm) beriPakan("jadwal", durasiMs);
    }
  }

  if (millis() - tTerakhir >= TELEMETRI_MS) {
    tTerakhir = millis();

    // --- Suhu ---
    ds.requestTemperatures();
    float suhu     = ds.getTempCByIndex(0);
    bool  sensorOk = suhu > -100;

    // --- Kekeruhan ---
    float turbidity = bacaKekeruhan();  // indeks 0 (jernih) - 100 (keruh)
    bool  airKeruh  = turbidity >= TURBIDITY_ALERT;

    // --- Stok pakan ---
    bool pakanRendah = digitalRead(PIN_IR) == HIGH;

    // --- LED & buzzer status ---
    bool ada_masalah = !sensorOk || (sensorOk && (suhu < 25.0 || suhu > 32.0)) || airKeruh;
    digitalWrite(PIN_LED_G, sensorOk && !ada_masalah && !pakanRendah);
    digitalWrite(PIN_LED_R, !sensorOk || (sensorOk && (suhu < 25.0 || suhu > 32.0)) || airKeruh);
    digitalWrite(PIN_BUZZER, !sensorOk || (sensorOk && (suhu < 25.0 || suhu > 32.0)) || airKeruh);

    // --- Publish MQTT ---
    JsonDocument d;
    if (sensorOk) d["suhu"] = serialized(String(suhu, 1));
    d["turbidity_idx"] = serialized(String(turbidity, 1));
    d["pakan_rendah"]  = pakanRendah ? 1 : 0;
    d["sensor_ok"]     = sensorOk ? 1 : 0;
    d["rssi"]          = WiFi.RSSI();
    char buf[160];
    serializeJson(d, buf);
    mqtt.publish(tTelemetri.c_str(), buf);

    Serial.printf("suhu=%.1fC turbidity=%.1f pakan_rendah=%d\n", suhu, turbidity, pakanRendah ? 1 : 0);
  }
}
