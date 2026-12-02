"""Halaman kontrol pakan: jadwal dan pakan manual lewat MQTT.

Topik (KOLAM_ID = nomor kolam):
  kolam/<id>/jadwal    retained  {"jam": ["07:00", "17:00"], "durasi_ms": 800}
  kolam/<id>/perintah  sekali    {"aksi": "pakan", "durasi_ms": 800}
"""
import base64
import hmac
import html
import json
import os
import re
import threading
import time
import binascii
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import paho.mqtt.client as mqtt

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER", "")
MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD", "")
USER = os.environ["CONTROL_USER"]
PASSWORD = os.environ["CONTROL_PASSWORD"]
KOLAM = os.environ.get("KOLAM_ID", "1")
DATA_FILE = os.environ.get("DATA_FILE", "/data/jadwal.json")
PORT = int(os.environ.get("PORT", "8080"))

T_JADWAL = f"kolam/{KOLAM}/jadwal"
T_PERINTAH = f"kolam/{KOLAM}/perintah"
T_STATUS = f"kolam/{KOLAM}/status"
T_TELEMETRI = f"kolam/{KOLAM}/telemetri"
T_PAKAN = f"kolam/{KOLAM}/pakan"

DEFAULT = {"jam": ["07:00", "17:00"], "durasi_ms": 800}
JAM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
lock = threading.Lock()
state = {"status": "belum ada data", "suhu": None, "waktu_data": None, "pakan_terakhir": None}
SESSION_COOKIE = "kontrol_sesi"
SESSION_TTL_SECONDS = 12 * 60 * 60


def load_jadwal():
    try:
        with open(DATA_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return dict(DEFAULT)


def save_jadwal(j):
    os.makedirs(os.path.dirname(DATA_FILE) or ".", exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(j, f)
    os.replace(tmp, DATA_FILE)


jadwal = load_jadwal()


def on_connect(c, userdata, flags, rc, props=None):
    c.subscribe([(T_STATUS, 0), (T_TELEMETRI, 0), (T_PAKAN, 0)])
    with lock:
        c.publish(T_JADWAL, json.dumps(jadwal), qos=1, retain=True)


def on_message(c, userdata, msg):
    try:
        payload = msg.payload.decode()
        with lock:
            if msg.topic == T_STATUS:
                state["status"] = payload
            elif msg.topic == T_TELEMETRI:
                d = json.loads(payload)
                state["suhu"] = d.get("suhu")
                state["waktu_data"] = time.strftime("%H:%M:%S")
            elif msg.topic == T_PAKAN:
                d = json.loads(payload)
                state["pakan_terakhir"] = f'{time.strftime("%H:%M:%S")} ({d.get("sumber", "?")})'
    except (ValueError, UnicodeDecodeError):
        pass


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"kontrol-{KOLAM}")
if MQTT_USER:
    client.username_pw_set(MQTT_USER, MQTT_PASSWORD)
client.on_connect = on_connect
client.on_message = on_message
client.reconnect_delay_set(1, 30)
client.connect_async(MQTT_HOST, MQTT_PORT)
client.loop_start()


def parse_durasi(v):
    d = int(v)
    if not 200 <= d <= 3000:
        raise ValueError("Durasi harus 200 sampai 3000 ms.")
    return d


def parse_jam(v):
    items = sorted({x.strip() for x in v.replace(";", ",").split(",") if x.strip()})
    if not items or len(items) > 6:
        raise ValueError("Isi 1 sampai 6 jam, dipisah koma.")
    for x in items:
        if not JAM_RE.match(x):
            raise ValueError(f"Format jam salah: {x}. Pakai HH:MM, mis. 07:00.")
    return items


def page(pesan="", galat=False):
    with lock:
        j = dict(jadwal)
        s = dict(state)
    e = html.escape
    notif = f'<p class="{"err" if galat else "ok"}">{e(pesan)}</p>' if pesan else ""
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kontrol pakan kolam {e(KOLAM)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:520px;margin:24px auto;padding:0 16px;color:#1b1f23}}
h1{{font-size:1.3rem}}section{{border:1px solid #d0d7de;border-radius:8px;padding:16px;margin:16px 0}}
label{{display:block;margin:8px 0 4px;font-weight:600}}input{{width:100%;padding:8px;box-sizing:border-box;font-size:1rem}}
button{{margin-top:12px;padding:10px 16px;font-size:1rem;cursor:pointer}}.ok{{color:#116329}}.err{{color:#b42318}}
small{{color:#57606a}}</style></head><body>
<h1>Kontrol pakan - kolam {e(KOLAM)}</h1>{notif}
<section><b>Status</b><br>Perangkat: {e(str(s["status"]))}<br>
Suhu terakhir: {e(str(s["suhu"])) if s["suhu"] is not None else "-"} &deg;C ({e(s["waktu_data"] or "-")})<br>
Pakan terakhir: {e(s["pakan_terakhir"] or "-")}</section>
<section><form method="post" action="pakan"><b>Pakan manual</b>
<label for="d1">Durasi buka servo (ms)</label>
<input id="d1" name="durasi_ms" type="number" min="200" max="3000" value="{j["durasi_ms"]}">
<button type="submit">Beri pakan sekarang</button></form></section>
<section><form method="post" action="jadwal"><b>Jadwal pakan</b>
<label for="jam">Jam (WIB), pisahkan dengan koma</label>
<input id="jam" name="jam" value="{e(", ".join(j["jam"]))}">
<label for="d2">Durasi buka servo (ms)</label>
<input id="d2" name="durasi_ms" type="number" min="200" max="3000" value="{j["durasi_ms"]}">
<button type="submit">Simpan jadwal</button>
<br><small>Jadwal disimpan di ESP32 dan tetap jalan saat Wi-Fi putus.</small></form></section>
<p><a href="/">Kembali ke dashboard</a></p></body></html>""".encode()


def login_page(galat=False):
    pesan = '<p class="err">Nama pengguna atau kata sandi salah.</p>' if galat else ""
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Login kontrol pakan</title>
<style>body{{font-family:system-ui,sans-serif;background:#f6f8fa;margin:0}}
.box{{max-width:360px;margin:72px auto;padding:24px;background:white;border:1px solid #d0d7de;border-radius:10px}}
h1{{font-size:1.35rem;margin-top:0}}label{{display:block;margin:12px 0 6px;font-weight:600}}
input{{width:100%;padding:10px;box-sizing:border-box;font-size:1rem}}button{{width:100%;margin-top:18px;padding:11px;font-size:1rem;cursor:pointer}}
.err{{color:#b42318}}</style></head><body><main class="box">
<h1>Kontrol pakan kolam {html.escape(KOLAM)}</h1>{pesan}
<form method="post" action="/kontrol/login">
<label for="u">Nama pengguna</label><input id="u" name="username" autocomplete="username" required>
<label for="p">Kata sandi</label><input id="p" name="password" type="password" autocomplete="current-password" required>
<button type="submit">Masuk</button></form></main></body></html>""".encode()


def session_token():
    expiry = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{USER}:{expiry}".encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    signature = hmac.new(PASSWORD.encode(), encoded.encode(), "sha256").hexdigest()
    return f"{encoded}.{signature}"


def valid_session_token(token):
    try:
        encoded, signature = token.rsplit(".", 1)
        expected = hmac.new(PASSWORD.encode(), encoded.encode(), "sha256").hexdigest()
        if not hmac.compare_digest(signature, expected):
            return False
        padding = "=" * (-len(encoded) % 4)
        payload = base64.urlsafe_b64decode(encoded + padding).decode()
        user, expiry_text = payload.rsplit(":", 1)
        return hmac.compare_digest(user, USER) and int(expiry_text) > int(time.time())
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def authed(self):
        cookie = self.headers.get("Cookie", "")
        for item in cookie.split(";"):
            name, sep, value = item.strip().partition("=")
            if sep and name == SESSION_COOKIE:
                if valid_session_token(value):
                    return True
                break
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                u, _, p = base64.b64decode(h[6:]).decode().partition(":")
                ok_u = hmac.compare_digest(u.encode(), USER.encode())
                ok_p = hmac.compare_digest(p.encode(), PASSWORD.encode())
                return ok_u and ok_p
            except (ValueError, UnicodeDecodeError):
                return False
        return False

    def send(self, code, body=b"", ctype="text/html; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def deny(self):
        self.send(200, login_page())

    def do_GET(self):
        if self.path == "/sehat":
            return self.send(200, b"ok", "text/plain")
        if not self.authed():
            return self.deny()
        self.send(200, page())

    def do_POST(self):
        n = min(int(self.headers.get("Content-Length", 0) or 0), 4096)
        try:
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        except UnicodeDecodeError:
            form = {}

        if self.path in ("/login", "/kontrol/login"):
            u = form.get("username", "")
            p = form.get("password", "")
            if hmac.compare_digest(u.encode(), USER.encode()) and hmac.compare_digest(p.encode(), PASSWORD.encode()):
                cookie = f"{SESSION_COOKIE}={session_token()}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"
                self.send(303, b"", extra={"Location": "/kontrol/", "Set-Cookie": cookie})
            else:
                self.send(200, login_page(galat=True))
            return

        if not self.authed():
            return self.deny()
        global jadwal
        try:
            if self.path == "/pakan":
                d = parse_durasi(form.get("durasi_ms", ""))
                client.publish(T_PERINTAH, json.dumps({"aksi": "pakan", "durasi_ms": d}), qos=1)
                return self.send(200, page(f"Perintah pakan dikirim ({d} ms)."))
            if self.path == "/jadwal":
                j = {"jam": parse_jam(form.get("jam", "")), "durasi_ms": parse_durasi(form.get("durasi_ms", ""))}
                with lock:
                    jadwal = j
                    save_jadwal(j)
                    client.publish(T_JADWAL, json.dumps(j), qos=1, retain=True)
                return self.send(200, page("Jadwal disimpan: " + ", ".join(j["jam"])))
            self.send(404, b"tidak ditemukan", "text/plain")
        except ValueError as ex:
            self.send(400, page(str(ex), galat=True))


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
