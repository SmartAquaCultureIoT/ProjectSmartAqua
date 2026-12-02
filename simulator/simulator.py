"""ESP32 tiruan: kirim data, jalankan jadwal, dan balas perintah pakan.

Contoh uji alert:
  SUHU=34 python simulator.py              # suhu terlalu tinggi
  TURBIDITY=75 python simulator.py         # kekeruhan tinggi (air keruh)
  PAKAN_RENDAH=1 python simulator.py       # stok menipis
  SENSOR_OK=0 python simulator.py          # sensor rusak
Hentikan (Ctrl+C) untuk menguji alert perangkat offline.
"""
import json
import os
import random
import time

import paho.mqtt.client as mqtt

HOST        = os.environ.get("MQTT_HOST", "localhost")
PORT        = int(os.environ.get("MQTT_PORT", "1883"))
USER        = os.environ.get("MQTT_USER", "")
PASSWORD    = os.environ.get("MQTT_PASSWORD", "")
KOLAM       = os.environ.get("KOLAM_ID", "1")
INTERVAL    = float(os.environ.get("INTERVAL", "10"))
SUHU        = float(os.environ.get("SUHU", "28.5"))
TURBIDITY   = float(os.environ.get("TURBIDITY", "15.0"))  # indeks 0-100; <50 jernih, >=50 keruh
PAKAN_RENDAH = int(os.environ.get("PAKAN_RENDAH", "0"))
SENSOR_OK   = int(os.environ.get("SENSOR_OK", "1"))

t = lambda x: f"kolam/{KOLAM}/{x}"
jadwal   = {"jam": [], "durasi_ms": 800}
terakhir = ""


def pakan(c, sumber, durasi):
    c.publish(t("pakan"), json.dumps({"sumber": sumber, "durasi_ms": durasi}), qos=1)
    print("pakan:", sumber, durasi, flush=True)


def on_connect(c, u, f, rc, p=None):
    c.publish(t("status"), "online", qos=1, retain=True)
    c.subscribe([(t("jadwal"), 1), (t("perintah"), 1)])


def on_message(c, u, msg):
    global jadwal
    try:
        d = json.loads(msg.payload.decode())
    except ValueError:
        return
    if msg.topic == t("jadwal"):
        jadwal = d
        print("jadwal:", d, flush=True)
    elif msg.topic == t("perintah") and d.get("aksi") == "pakan":
        pakan(c, "manual", int(d.get("durasi_ms", jadwal["durasi_ms"])))


c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"esp32-tiruan-{KOLAM}")
if USER:
    c.username_pw_set(USER, PASSWORD)
c.will_set(t("status"), "offline", qos=1, retain=True)
c.on_connect, c.on_message = on_connect, on_message
c.connect(HOST, PORT)
c.loop_start()
try:
    while True:
        suhu      = round(SUHU + random.uniform(-0.3, 0.3), 1)
        turbidity = round(max(0.0, min(100.0, TURBIDITY + random.uniform(-2, 2))), 1)
        payload = {
            "suhu":          suhu,
            "turbidity_idx": turbidity,
            "pakan_rendah":  PAKAN_RENDAH,
            "sensor_ok":     SENSOR_OK,
            "rssi":          -60,
        }
        c.publish(t("telemetri"), json.dumps(payload))
        print(f"telemetri: suhu={suhu}C turbidity_idx={turbidity} pakan_rendah={PAKAN_RENDAH}", flush=True)

        hm = time.strftime("%H:%M")
        if hm in jadwal.get("jam", []) and hm != terakhir:
            terakhir = hm
            pakan(c, "jadwal", int(jadwal.get("durasi_ms", 800)))
        time.sleep(INTERVAL)
except KeyboardInterrupt:
    c.disconnect()
