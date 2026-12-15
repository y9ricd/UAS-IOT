---
title: Keamanan Ruangan IoT
emoji: 🛡️
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
---

# Keamanan Ruangan IoT (ESP32-CAM + YOLOv8-Pose + Firebase + Telegram)

Server Cloud Push/Pull (`cloud_server.py`) yang berjalan 100% online di Hugging Face Spaces (tanpa VPS berbayar dan tanpa laptop lokal).

## Endpoint
- `GET /` dan `GET /health` — status server & koneksi ESP32-CAM
- `POST /api/device/heartbeat` — heartbeat sensor & antrean perintah ESP32 (header `X-Device-Key`)
- `POST /api/device/frame` — unggah frame JPEG kamera untuk analisis YOLOv8-Pose & perintah `/foto` (header `X-Device-Key`)

## Secrets Wajib (Atur di Settings -> Variables and secrets)
- `CLOUD_DEVICE_KEY`
- `FIREBASE_CRED_JSON`
- `BOT_TOKEN`
- `CHAT_ID`
