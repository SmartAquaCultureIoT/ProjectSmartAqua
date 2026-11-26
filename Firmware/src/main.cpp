#include <Arduino.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>

// Definisi Pin
#define PH_PIN 34
#define TURBIDITY_PIN 35
#define SERVO_PIN 18
#define BUTTON_PIN 4
#define LED_PIN 2

Servo servoPakan;
unsigned long previousMillis = 0;
const long intervalJson = 2000; // Interval telemetri JSON 2 detik
uint32_t seq = 0;

// Variabel status tombol (Manual)
bool lastButtonState = HIGH;
unsigned long lastDebounceTime = 0;
unsigned long debounceDelay = 50;

// --- VARIABEL PAKAN OTOMATIS ---
unsigned long previousFeedMillis = 0;
const long jadwalFeedInterval = 15000; // Waktu tunggu jadwal pakan (Simulasi: 15 detik)
const long durasiBukaPakan = 3000;     // Durasi wadah terbuka (Simulasi: 3 detik)
bool isFeedingOtomatis = false;        // Status apakah sedang memberi pakan otomatis

void setup() {
  Serial.begin(115200);
  
  pinMode(PH_PIN, INPUT);
  pinMode(TURBIDITY_PIN, INPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(LED_PIN, OUTPUT);
  
  servoPakan.attach(SERVO_PIN);
  servoPakan.write(0); // Posisi awal wadah pakan tertutup
  
  Serial.println("Sistem Smart Aquaculture Bengkulu Dimulai...");
  Serial.println("Pakan otomatis akan terbuka setiap 15 detik selama 3 detik.");
}

void loop() {
  unsigned long currentMillis = millis();

  // 1. Eksekusi Tombol Manual (Prioritas)
  bool reading = digitalRead(BUTTON_PIN);
  if (reading != lastButtonState) {
    lastDebounceTime = currentMillis;
  }
  
  if ((currentMillis - lastDebounceTime) > debounceDelay) {
    if (reading == LOW) { // Tombol ditekan
      servoPakan.write(90); // Buka wadah pakan manual
      Serial.println("Pakan MANUAL diberikan!");
    } else if (reading == HIGH && !isFeedingOtomatis) {
      // Pastikan servo hanya tertutup jika tidak sedang dalam siklus pakan otomatis
      servoPakan.write(0);
    }
  }
  lastButtonState = reading;

  // 2. Logika Penjadwalan Pakan Otomatis (Tanpa mengganggu sistem lain)
  if (!isFeedingOtomatis && (currentMillis - previousFeedMillis >= jadwalFeedInterval)) {
    // Waktunya makan otomatis!
    previousFeedMillis = currentMillis;
    isFeedingOtomatis = true;
    servoPakan.write(90); // Buka wadah
    Serial.println("--> JADWAL OTOMATIS: Wadah pakan TERBUKA!");
  }

  // Logika untuk menutup kembali wadah pakan setelah 3 detik
  if (isFeedingOtomatis && (currentMillis - previousFeedMillis >= durasiBukaPakan)) {
    isFeedingOtomatis = false;
    servoPakan.write(0); // Tutup wadah
    // Reset timer agar jadwal 15 detik dihitung setelah pakan tertutup
    previousFeedMillis = currentMillis; 
    Serial.println("--> JADWAL OTOMATIS: Wadah pakan TERTUTUP.");
  }

  // 3. Serialisasi JSON & Telemetri Kualitas Air (Setiap 2 detik)
  if (currentMillis - previousMillis >= intervalJson) {
    previousMillis = currentMillis;
    seq++;

    int raw_ph = analogRead(PH_PIN);
    int raw_turbidity = analogRead(TURBIDITY_PIN);

    float ph_value = (raw_ph / 4095.0) * 14.0; 
    float turbidity_ntu = (raw_turbidity / 4095.0) * 1000.0; 

    bool alertStatus = false;
    if (ph_value < 6.5 || ph_value > 8.5 || turbidity_ntu > 400.0) {
      alertStatus = true;
      digitalWrite(LED_PIN, HIGH);
    } else {
      digitalWrite(LED_PIN, LOW);
    }

    StaticJsonDocument<256> doc;
    doc["device_id"] = "ESP32_AQUA_BKL_01";
    doc["seq"] = seq;
    doc["uptime_ms"] = currentMillis;
    doc["ph_value"] = ph_value;
    doc["turbidity_ntu"] = turbidity_ntu;
    doc["alert"] = alertStatus;
    // Tambahkan status pakan ke log JSON agar backend tahu
    doc["feeding_active"] = (isFeedingOtomatis || reading == LOW); 

    serializeJson(doc, Serial);
    Serial.println();
  }
}