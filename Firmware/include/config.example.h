#pragma once
// Salin file ini menjadi config.h (config.h jangan di-commit).

#define DEVICE_ID   "ESP32_AQUA_BKL_01"
#define FW_VERSION  "0.1.0"

// WiFi. Wokwi: SSID "Wokwi-GUEST", tanpa password, channel 6. Perangkat asli: channel 0 (auto).
#define WIFI_SSID     "Wokwi-GUEST"
#define WIFI_PASS     ""
#define WIFI_CHANNEL  6

// Broker. Wokwi tidak bisa menjangkau localhost -> pakai broker cloud (TLS 8883).
#define MQTT_HOST     "isi-host-broker"
#define MQTT_PORT     8883
#define MQTT_USE_TLS  1
#define MQTT_USER     DEVICE_ID
#define MQTT_PASS     "isi-password"

// Interval (jadwal pakan = simulasi)
#define TELEMETRY_MS      2000
#define FEED_INTERVAL_MS  15000
#define FEED_OPEN_MS      3000

// Ambang alert (sesuaikan dengan jenis ikan)
#define TEMP_LOW_C     24.0f
#define TEMP_HIGH_C    32.0f
#define TURB_HIGH_NTU  400.0f