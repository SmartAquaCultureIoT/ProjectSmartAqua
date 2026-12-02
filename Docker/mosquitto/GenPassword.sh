#!/usr/bin/env sh
# Membuat password.txt (hash) lewat container mosquitto.
set -e
cd "$(dirname "$0")"

GATEWAY_PASS="${MQTT_GATEWAY_PASS:-pass_gateway_bengkulu}"
BACKEND_PASS="${MQTT_BACKEND_PASS:-pass_backend_bengkulu}"
DEVICE_PASS="${MQTT_DEVICE_PASS:-pass_device_bengkulu}"
DEVICE_ID="${DEVICE_ID:-ESP32_AQUA_BKL_01}"

rm -f password.txt && touch password.txt
run() {
  docker run --rm -v "$PWD:/m" eclipse-mosquitto:2.0 \
    mosquitto_passwd -b /m/password.txt "$1" "$2"
}
run gateway_worker "$GATEWAY_PASS"
run backend_api "$BACKEND_PASS"
run "$DEVICE_ID" "$DEVICE_PASS"
echo "password.txt dibuat."
