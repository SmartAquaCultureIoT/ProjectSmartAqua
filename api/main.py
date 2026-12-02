"""API AquaMini — REST API untuk sistem pemantauan dan kontrol kolam ikan.

Endpoint:
  GET  /                        Info API
  GET  /kolam/{kolam_id}/sensor Data sensor terbaru dari InfluxDB
  GET  /kolam/{kolam_id}/jadwal Jadwal pakan aktif
  PUT  /kolam/{kolam_id}/jadwal Ubah jadwal pakan
  POST /kolam/{kolam_id}/pakan  Kirim perintah pakan manual
  GET  /kolam/{kolam_id}/riwayat Riwayat data sensor (time-series)
  POST /auth/token              Login, dapatkan JWT

Keamanan: Bearer JWT (HS256), masa berlaku 1 jam.
Dokumentasi OpenAPI 3.1: http://localhost:8000/docs
"""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated

import paho.mqtt.publish as publish
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from influxdb_client import InfluxDBClient
from influxdb_client.client.exceptions import InfluxDBError
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Konfigurasi (dari environment)
# ---------------------------------------------------------------------------
INFLUX_URL   = os.environ.get("INFLUX_URL", "http://influxdb:8086")
INFLUX_TOKEN = os.environ["INFLUX_TOKEN"]
INFLUX_ORG   = os.environ.get("INFLUX_ORG", "kolam-org")
INFLUX_BUCKET = os.environ.get("INFLUX_BUCKET", "kolam")

MQTT_HOST    = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT    = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER    = os.environ.get("MQTT_USER", "")
MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD", "")

API_USER     = os.environ["API_USER"]
API_PASSWORD = os.environ["API_PASSWORD"]   # sudah di-hash bcrypt
JWT_SECRET   = os.environ["JWT_SECRET"]     # string acak panjang
JWT_ALGO     = "HS256"
JWT_EXPIRE_MINUTES = 60

# ---------------------------------------------------------------------------
# Aplikasi FastAPI
# ---------------------------------------------------------------------------
app = FastAPI(
    title="AquaMini API",
    summary="REST API pemantauan dan kontrol kolam ikan berbasis IoT.",
    description=(
        "API ini menyediakan akses ke data sensor (suhu, kekeruhan), "
        "kontrol pakan manual, dan manajemen jadwal pakan. "
        "Semua endpoint (kecuali `/auth/token`) memerlukan Bearer JWT."
    ),
    version="1.0.0",
    openapi_tags=[
        {"name": "auth",   "description": "Login dan perolehan token JWT."},
        {"name": "sensor", "description": "Data sensor terbaru dari InfluxDB."},
        {"name": "pakan",  "description": "Perintah pakan dan manajemen jadwal."},
    ],
)

# ---------------------------------------------------------------------------
# Autentikasi JWT
# ---------------------------------------------------------------------------
pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/token")


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


def buat_token(username: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRE_MINUTES)
    return jwt.encode({"sub": username, "exp": exp}, JWT_SECRET, algorithm=JWT_ALGO)


def verifikasi_token(token: Annotated[str, Depends(oauth2)]) -> str:
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token tidak valid atau sudah kedaluwarsa.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        username: str = payload.get("sub", "")
        if not username:
            raise exc
        return username
    except JWTError:
        raise exc


# ---------------------------------------------------------------------------
# Model data
# ---------------------------------------------------------------------------
JAM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class LoginForm(BaseModel):
    username: str
    password: str


class DataSensor(BaseModel):
    kolam: str
    suhu: float | None = Field(None, description="Suhu air (°C)")
    turbidity_idx: float | None = Field(None, description="Indeks kekeruhan 0–100")
    pakan_rendah: bool | None = Field(None, description="Stok pakan rendah?")
    sensor_ok: bool | None = Field(None, description="Sensor berfungsi normal?")
    rssi: int | None = Field(None, description="Kekuatan sinyal Wi-Fi (dBm)")
    waktu: str | None = Field(None, description="Waktu data terakhir (ISO 8601)")


class Jadwal(BaseModel):
    jam: list[str] = Field(
        ["07:00", "17:00"],
        description="Daftar jam pakan (format HH:MM, WIB), 1–6 entri.",
        examples=[["07:00", "12:00", "17:00"]],
    )
    durasi_ms: int = Field(
        800,
        ge=200,
        le=3000,
        description="Durasi buka servo (ms), 200–3000.",
    )

    @field_validator("jam")
    @classmethod
    def validasi_jam(cls, v):
        if not v or len(v) > 6:
            raise ValueError("Isi 1 sampai 6 jam.")
        for x in v:
            if not JAM_RE.match(x):
                raise ValueError(f"Format jam salah: {x}. Gunakan HH:MM, mis. 07:00.")
        return sorted(set(v))


class PerintahPakan(BaseModel):
    durasi_ms: int = Field(
        800,
        ge=200,
        le=3000,
        description="Durasi buka servo (ms), 200–3000.",
    )


class TitikData(BaseModel):
    waktu: str
    suhu: float | None = None
    turbidity_idx: float | None = None


# ---------------------------------------------------------------------------
# Helper InfluxDB
# ---------------------------------------------------------------------------
def influx_client():
    return InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG)


def query_last(kolam_id: str) -> dict:
    q = f"""
from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -15m)
  |> filter(fn: (r) => r._measurement == "telemetri" and r.kolam == "{kolam_id}")
  |> last()
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
"""
    try:
        with influx_client() as c:
            tables = c.query_api().query(q)
            for table in tables:
                for rec in table.records:
                    return rec.values
    except InfluxDBError:
        pass
    return {}


def query_riwayat(kolam_id: str, menit: int = 60) -> list[dict]:
    q = f"""
from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -{menit}m)
  |> filter(fn: (r) => r._measurement == "telemetri"
      and r.kolam == "{kolam_id}"
      and (r._field == "suhu" or r._field == "turbidity_idx"))
  |> aggregateWindow(every: 1m, fn: mean, createEmpty: false)
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> sort(columns: ["_time"])
"""
    hasil = []
    try:
        with influx_client() as c:
            for table in c.query_api().query(q):
                for rec in table.records:
                    hasil.append({
                        "waktu": rec.get_time().isoformat(),
                        "suhu": rec.values.get("suhu"),
                        "turbidity_idx": rec.values.get("turbidity_idx"),
                    })
    except InfluxDBError:
        pass
    return hasil


# ---------------------------------------------------------------------------
# Helper MQTT publish
# ---------------------------------------------------------------------------
def mqtt_publish(topic: str, payload: dict):
    auth = {"username": MQTT_USER, "password": MQTT_PASSWORD} if MQTT_USER else None
    try:
        publish.single(
            topic,
            payload=json.dumps(payload),
            hostname=MQTT_HOST,
            port=MQTT_PORT,
            auth=auth,
            qos=1,
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Gagal kirim ke broker MQTT: {exc}")


# ---------------------------------------------------------------------------
# Endpoint: auth
# ---------------------------------------------------------------------------
@app.post(
    "/auth/token",
    response_model=Token,
    tags=["auth"],
    summary="Login dan dapatkan JWT",
)
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()]):
    """Login dengan username dan password. Kembalikan Bearer JWT yang berlaku 1 jam."""
    ok_user = form.username == API_USER
    ok_pass = pwd_ctx.verify(form.password, API_PASSWORD) if ok_user else False
    if not (ok_user and ok_pass):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Username atau password salah.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Token(access_token=buat_token(form.username))


# ---------------------------------------------------------------------------
# Endpoint: info
# ---------------------------------------------------------------------------
@app.get("/", tags=["auth"], summary="Info API")
def root():
    """Kembalikan info dasar API. Tidak memerlukan token."""
    return {
        "nama": "AquaMini API",
        "versi": "1.0.0",
        "docs": "/docs",
        "status": "aktif",
    }


# ---------------------------------------------------------------------------
# Endpoint: sensor
# ---------------------------------------------------------------------------
@app.get(
    "/kolam/{kolam_id}/sensor",
    response_model=DataSensor,
    tags=["sensor"],
    summary="Data sensor terbaru",
)
def sensor_terbaru(
    kolam_id: str,
    _: Annotated[str, Depends(verifikasi_token)],
):
    """
    Ambil data sensor terbaru dari InfluxDB (window 15 menit terakhir).

    - **kolam_id**: nomor kolam, mis. `1`
    """
    data = query_last(kolam_id)
    if not data:
        raise HTTPException(status_code=404, detail="Tidak ada data sensor dalam 15 menit terakhir.")
    return DataSensor(
        kolam=kolam_id,
        suhu=data.get("suhu"),
        turbidity_idx=data.get("turbidity_idx"),
        pakan_rendah=bool(data.get("pakan_rendah")) if data.get("pakan_rendah") is not None else None,
        sensor_ok=bool(data.get("sensor_ok")) if data.get("sensor_ok") is not None else None,
        rssi=data.get("rssi"),
        waktu=data.get("_time").isoformat() if data.get("_time") else None,
    )


@app.get(
    "/kolam/{kolam_id}/riwayat",
    response_model=list[TitikData],
    tags=["sensor"],
    summary="Riwayat data sensor",
)
def riwayat(
    kolam_id: str,
    menit: int = 60,
    _: Annotated[str, Depends(verifikasi_token)],
):
    """
    Riwayat data suhu dan kekeruhan, dirata-rata per menit.

    - **kolam_id**: nomor kolam
    - **menit**: rentang waktu ke belakang (default 60, maks 1440)
    """
    menit = max(1, min(menit, 1440))
    data = query_riwayat(kolam_id, menit)
    return [TitikData(**d) for d in data]


# ---------------------------------------------------------------------------
# Endpoint: pakan
# ---------------------------------------------------------------------------
@app.post(
    "/kolam/{kolam_id}/pakan",
    tags=["pakan"],
    summary="Kirim perintah pakan manual",
    status_code=status.HTTP_202_ACCEPTED,
)
def pakan_manual(
    kolam_id: str,
    perintah: PerintahPakan,
    _: Annotated[str, Depends(verifikasi_token)],
):
    """
    Kirim perintah pakan sekali pakai ke ESP32 melalui broker MQTT.

    - **kolam_id**: nomor kolam
    - **durasi_ms**: durasi buka servo, 200–3000 ms
    """
    mqtt_publish(
        f"kolam/{kolam_id}/perintah",
        {"aksi": "pakan", "durasi_ms": perintah.durasi_ms},
    )
    return {"pesan": f"Perintah pakan dikirim ke kolam {kolam_id}.", "durasi_ms": perintah.durasi_ms}


@app.get(
    "/kolam/{kolam_id}/jadwal",
    response_model=Jadwal,
    tags=["pakan"],
    summary="Ambil jadwal pakan aktif",
)
def get_jadwal(
    kolam_id: str,
    _: Annotated[str, Depends(verifikasi_token)],
):
    """
    Baca jadwal pakan yang tersimpan di file data.
    File ini diperbarui setiap kali PUT /jadwal dipanggil.
    """
    path = f"/data/jadwal_{kolam_id}.json"
    try:
        with open(path) as f:
            return Jadwal(**json.load(f))
    except (OSError, ValueError):
        return Jadwal()


@app.put(
    "/kolam/{kolam_id}/jadwal",
    response_model=Jadwal,
    tags=["pakan"],
    summary="Ubah jadwal pakan",
)
def set_jadwal(
    kolam_id: str,
    jadwal: Jadwal,
    _: Annotated[str, Depends(verifikasi_token)],
):
    """
    Simpan jadwal pakan baru dan kirim ke ESP32 via MQTT (retained).

    Jadwal tersimpan di ESP32 dan tetap berjalan saat Wi-Fi terputus.
    """
    path = f"/data/jadwal_{kolam_id}.json"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(jadwal.model_dump(), f)
    os.replace(tmp, path)
    mqtt_publish(
        f"kolam/{kolam_id}/jadwal",
        jadwal.model_dump(),
    )
    return jadwal
