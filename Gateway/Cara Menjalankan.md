cd "E:\DIMAS\Coding\Tugas Iot-SmartAquaCulture\SmartAquaCultureIoT\Gateway"
$env:MQTT_USER = "gateway_worker"
$env:MQTT_PASS = "pass_gateway_bengkulu"
go run .
ini menjalankan MqTT

cd "E:\DIMAS\Coding\Tugas Iot-SmartAquaCulture\SmartAquaCultureIoT\Docker\mosquitto"
$m = "E:\DIMAS\Coding\Mosquitto"
& "$m\mosquitto_passwd.exe" -b -c password.local gateway_worker pass_gateway_bengkulu
& "$m\mosquitto_passwd.exe" -b    password.local backend_api    pass_backend_bengkulu
& "$m\mosquitto_passwd.exe" -b    password.local ESP32_AQUA_BKL_01 pass_device_bengkulu
& "$m\mosquitto.exe" -c local.conf -v