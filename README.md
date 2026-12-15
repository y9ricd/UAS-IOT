# Sistem Keamanan Ruangan IoT (ESP32-CAM + YOLOv8-Pose + PIR + Firebase + Flutter)

Sistem pemantauan keamanan ruangan berbasis **IoT** dan **Computer Vision** yang memadukan **ESP32-CAM**, sensor gerak **PIR**, deteksi tubuh manusia **YOLOv8-Pose** (validasi anatomi + syarat gerak agar motor/benda diam tidak memicu alarm palsu), **Firebase Firestore**, **Bot Telegram**, dan **Aplikasi Android Flutter** dengan Live Kamera & tombol perintah gaya Telegram.

---

## Arsitektur Sistem

```mermaid
flowchart LR
    ESP["ESP32-CAM + PIR + Buzzer + LED Flash"]
    SRV["Cloud Server / Python YOLOv8-Pose<br/>(Google Colab / Cloud VPS / Lokal)"]
    FB["Firebase Auth & Cloud Firestore"]
    TG["Telegram Bot API"]
    APP["Aplikasi Android Flutter<br/>(Beranda, Live, Perintah, Riwayat)"]

    ESP <-->|"HTTPS Keep-Alive (Heartbeat, Frame, Perintah)"| SRV
    SRV <-->|"Status, Riwayat, Foto, Antrean Perintah"| FB
    SRV <-->|"Peringatan Foto, 12 Perintah, Alarm Palsu"| TG
    FB <-->|"Real-Time Stream (4G/5G/WiFi)"| APP
    SRV -.->|"Live Camera Stream (Token)"| APP
```

---

## Fitur Utama

- **Deteksi Manusia Akurat (`yolov8n-pose.pt`):**
  - Validasi titik tubuh (≥ 5 titik dengan confidence ≥ 0,50; minimal 2 bahu atau 1 bahu + 1 pinggul; susunan kepala–bahu–pinggul wajar).
  - Filter **3 dari 5 frame** + **syarat pernah bergerak** (anti false positive pada motor parkir / benda diam).
  - Pelacakan per-ID dengan masa tenggang 10 detik: 1 alarm per orang baru, beberapa orang baru bersamaan digabung jadi 1 peringatan.
- **Dual-Mode Operasi (Lokal & Cloud Tanpa Laptop):**
  - **Mode Lokal / Tunnel (B1):** `monitor_yolo_pir.py` terhubung langsung ke MJPEG Port 81 / Snapshot Port 80 ESP32-CAM.
  - **Mode Cloud Push/Pull (B2):** `cloud_server.py` (FastAPI + Uvicorn) berjalan di **Google Colab** atau **Cloud VPS**; ESP32-CAM mengirim heartbeat + frame lewat HTTPS Keep-Alive tanpa perlu laptop/tunnel di rumah.
- **Aplikasi Android Flutter (`app_keamanan`):**
  - **Beranda:** status real-time Sistem/ESP32 Online-Offline, PIR, deteksi orang, LED flash, mode, jadwal, kontrol cepat, dan foto terbaru.
  - **Live:** live kamera ESP32-CAM dengan toggle **Kotak YOLO**, **Putar/Jeda**, zoom layar penuh, dan tombol kontrol langsung.
  - **Perintah:** konsol bot gaya Telegram dengan keyboard 3×4 permanen (`/foto`, `/status`, `/riwayat`, `/flash_on`, `/flash_off`, `/flash_auto`, `/aktif`, `/nonaktif`, `/rekap`, `/buzzer`, `/mode`, `/bantuan`) + input `/jadwal HH:MM-HH:MM`.
  - **Riwayat:** daftar kejadian + foto deteksi dan tombol **`Alarm palsu`** yang tersinkron dua arah ke SQLite & Firestore.
- **Keamanan:**
  - Kredensial dipisahkan ke `.env`, `serviceAccountKey.json`, `google-services.json`, dan `firebase_options.dart` (semuanya dikecualikan di `.gitignore`).
  - [firestore.rules](firestore.rules) mengunci seluruh akses klien ke UID pemilik dengan validasi skema ketat untuk antrean perintah.

---

## Pin Hardware ESP32-CAM (AI-Thinker)

| Komponen | Pin GPIO ESP32-CAM | Keterangan |
|---|---|---|
| Sensor PIR (HC-SR501) | `GPIO 13` | Input deteksi gerakan (`HIGH` = gerak) |
| Buzzer Aktif | `GPIO 14` | Pola alarm 2× (total 2 detik) & tes manual 3× pendek |
| LED Flash Bawaan | `GPIO 4` | PWM Soft-Start (`LEDC`, maks 63% duty) anti-restart |

---

## Struktur Proyek

```text
UAS-IOT/
├── sketch_dec10a/
│   └── sketch_dec10a.ino           # Firmware ESP32-CAM (Dual-Mode: Lokal Port 80/81 + Cloud B2 Keep-Alive)
├── app_keamanan/                   # Aplikasi Android Flutter (Auth, Beranda, Live, Perintah, Riwayat)
├── deploy/
│   ├── Keamanan_IoT_Colab.ipynb    # Notebook Google Colab siap pakai (gratis, tanpa credit card)
│   ├── PANDUAN_VPS_B1.md           # Panduan deploy VPS + Cloudflare Tunnel
│   ├── PANDUAN_VPS_B2.md           # Panduan deploy VPS Cloud Push/Pull
│   ├── Caddyfile                   # Reverse proxy HTTPS otomatis (Let's Encrypt)
│   ├── cloudflared-config.example.yml
│   ├── keamanan-iot.service        # Unit systemd untuk Cara B1
│   └── keamanan-cloud.service      # Unit systemd untuk Cara B2
├── docs/
│   ├── ATURAN.md                   # Aturan kerja & checklist pengujian alat nyata
│   └── PERUBAHAN.md                # Catatan lengkap riwayat perubahan & hasil uji
├── monitor_yolo_pir.py             # Backend Python mode lokal / headless
├── cloud_server.py                 # Backend Cloud Server FastAPI (Cara B2 + Live Camera)
├── firebase_sync.py                # Sinkronisasi real-time Firestore & antrean perintah transaksional
├── firestore.rules                 # Aturan keamanan Firestore (single-owner UID)
├── yolov8n-pose.pt                 # Model YOLOv8-Pose
├── Dockerfile                      # Container image untuk VPS Linux
├── docker-compose.yml              # Docker Compose Cara B1
├── docker-compose.cloud.yml        # Docker Compose Cara B2 + Caddy HTTPS
├── requirements-server.txt         # Dependency Python server (CPU-only PyTorch + OpenCV headless)
└── .env.example                    # Template variabel lingkungan
```

---

## Panduan Cepat Menjalankan

### 1. Mode Cloud Gratis di Google Colab (Tanpa VPS & Tanpa Laptop)
1. Upload [deploy/Keamanan_IoT_Colab.ipynb](deploy/Keamanan_IoT_Colab.ipynb) ke [colab.research.google.com](https://colab.research.google.com).
2. Jalankan Sel 1 → Sel 2 (isi URL repo & upload `serviceAccountKey.json`) → Sel 3 (isi `CLOUD_DEVICE_KEY`, `BOT_TOKEN`, `CHAT_ID`) → Sel 4.
3. Salin URL `https://*.trycloudflare.com` dari Sel 4 ke `cloudServerUrl` di [sketch_dec10a/sketch_dec10a.ino](sketch_dec10a/sketch_dec10a.ino), lalu upload ke ESP32-CAM (*Board: AI Thinker ESP32-CAM*, *Partition Scheme: Huge APP*).

### 2. Mode Cloud VPS (24/7 Permanen)
- Lihat panduan lengkap di [deploy/PANDUAN_VPS_B2.md](deploy/PANDUAN_VPS_B2.md) (ESP32 langsung ke VPS) atau [deploy/PANDUAN_VPS_B1.md](deploy/PANDUAN_VPS_B1.md) (VPS + Cloudflare Tunnel).

### 3. Mode Lokal (Laptop di WiFi yang Sama)
```bash
cp .env.example .env
pip install ultralytics opencv-python requests numpy python-dotenv firebase-admin
python monitor_yolo_pir.py
```

### 4. Build Aplikasi Android (Flutter)
```bash
cd app_keamanan
flutter pub get
flutter build apk --release
```
File APK rilis berada di `app_keamanan/build/app/outputs/flutter-apk/app-release.apk`.

---

## Dokumentasi Lanjutan
- Checklist & progres pengujian: [docs/ATURAN.md](docs/ATURAN.md)
- Log perubahan & hasil benchmark: [docs/PERUBAHAN.md](docs/PERUBAHAN.md)
