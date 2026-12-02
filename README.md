# AquaMini — Smart Aquaculture IoT

> Prototipe Pemantauan Suhu dan Kekeruhan Air serta Pemberi Pakan Ikan Otomatis Berbasis IoT

**Mata Kuliah:** Teknologi Internet of Things  
**Program Studi:** S1 Informatika, Fakultas Teknik, Universitas Bengkulu  
**Tema:** Solusi IoT untuk Bengkulu Tangguh dan Cerdas

---

## 👥 Nama Kelompok

| NIM | Nama |
|---|---|
| G1A023004 | Kenia Nurma Feblia |
| G1A023006 | Hesi Desta Lestari |
| G1A023044 | Primanda Nafissa Alfiansyah |
| G1A023092 | Mohammad Dimas Al Shiddiq |

---

## 📌 Deskripsi Proyek

AquaMini adalah sistem IoT skala prototipe untuk membantu pembudidaya ikan memantau kondisi air dan mengelola pemberian pakan secara otomatis dari jarak jauh.

**Parameter yang dipantau:**
- 🌡️ Suhu air (sensor DS18B20 tahan air)
- 💧 Kekeruhan air relatif (indeks 0–100, sensor LED + LDR rakitan)

**Fitur utama:**
- Pemberian pakan otomatis terjadwal dan manual via dashboard
- Peringatan otomatis (Telegram) saat suhu atau kekeruhan melewati ambang batas
- Dashboard Grafana yang dapat diakses dari luar jaringan
- Sistem berjalan 24 jam dengan Docker Compose (satu perintah)

---

## 🏗️ Arsitektur Sistem

```
Sensor → ESP32 ──MQTT/TLS──► Mosquitto → Subscriber → InfluxDB → Grafana
Dashboard ──HTTPS+JWT──► FastAPI ──MQTT──► Mosquitto → ESP32 → Servo (pakan)
```

**Stack teknologi:**
- **Firmware:** ESP32 (Arduino/C++)
- **Broker:** Mosquitto (MQTT over TLS, port 8883)
- **Backend:** FastAPI (OpenAPI 3.1)
- **Database:** InfluxDB (time-series)
- **Dashboard:** Grafana + alerting Telegram
- **Deployment:** Docker Compose

---

## 📁 Struktur Repository

```
ProjectSmartAqua/
├── Firmware/          # Kode ESP32 (sensor, MQTT, jadwal pakan)
├── BackEnd/           # FastAPI, endpoint REST, JWT
├── Docker/            # Konfigurasi Mosquitto, InfluxDB
├── grafana/           # Dashboard JSON, provisioning, alert rules
├── telegraf/          # Konfigurasi Telegraf (ingest MQTT → InfluxDB)
├── simulator/         # Simulator MQTT untuk testing tanpa hardware
├── mosquitto/         # Konfigurasi broker MQTT + ACL
├── caddy/             # Reverse proxy + TLS otomatis
├── control/           # Halaman kontrol pakan manual
└── docker-compose.yml # Jalankan seluruh stack dengan satu perintah
```

---

## 🚀 Cara Menjalankan

```bash
# Clone repo
git clone https://github.com/SmartAquaCultureIoT/ProjectSmartAqua.git
cd ProjectSmartAqua

# Jalankan semua layanan
docker compose up -d
```

Dashboard Grafana tersedia di `http://localhost:3000`

---

## ⚙️ Milestone

| Milestone | Keterangan |
|---|---|
| M1 | Proposal, arsitektur, BoM, Gantt chart |
| M2 | Firmware ESP32, MQTT, struktur topik & payload |
| M3 | API, database, Docker, TLS/ACL/JWT, Grafana + alerting |
| M4 | Live demo, artikel IEEE, poster A1, video |

---

## ⚠️ Catatan

- Kekeruhan yang diukur adalah **indeks relatif (0–100)**, bukan satuan NTU
- Sistem ini **tidak memantau pH, oksigen terlarut, atau amonia**
- Skala prototipe: demo di akuarium/ember kecil, bukan kolam produksi
- Jangan menyimpan kata sandi, token, atau private key di repositori ini