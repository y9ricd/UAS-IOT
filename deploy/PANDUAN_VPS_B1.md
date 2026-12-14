# Panduan Deploy Cloud VPS (Cara B1: VPS + Cloudflare Tunnel + Firebase)

Panduan ini memindahkan `monitor_yolo_pir.py` ke **Cloud VPS Linux** agar berjalan 24/7 tanpa laptop lokal, sementara **ESP32-CAM** tetap memakai firmware asli (`sketch_dec10a.ino`) dan diakses aman lewat **Cloudflare Tunnel**.

---

## Prasyarat

1. **Cloud VPS Linux** (Ubuntu 22.04/24.04, minimal **2 vCPU & 2 GB RAM** agar PyTorch + `yolov8n-pose.pt` tidak OOM).
2. **File kredensial lokal** (JANGAN pernah di-commit ke Git):
   - `.env`
   - `serviceAccountKey.json` (dari Firebase Console -> Project Settings -> Service Accounts)
3. **Cloudflare Tunnel (`cloudflared`)** berjalan di 1 perangkat/router yang satu WiFi dengan ESP32-CAM.

---

## Langkah 1: Pasang Cloudflare Tunnel di Jaringan WiFi ESP32-CAM

### Opsi 1A — Pakai Domain Sendiri (Permanen, Disarankan)
1. Install `cloudflared` di perangkat/router pada jaringan WiFi ESP32.
2. Login & buat tunnel:
   ```bash
   cloudflared tunnel login
   cloudflared tunnel create esp32-keamanan
   cloudflared tunnel route dns esp32-keamanan api-esp32.domain-anda.com
   cloudflared tunnel route dns esp32-keamanan stream-esp32.domain-anda.com
   ```
3. Salin `deploy/cloudflared-config.example.yml` menjadi `~/.cloudflared/config.yml`, ganti `GANTI_DENGAN_TUNNEL_ID`, IP lokal ESP32 (`192.168.1.100`), dan nama domain Anda.
4. Jalankan tunnel:
   ```bash
   cloudflared tunnel run esp32-keamanan
   ```

### Opsi 1B — Tes Cepat Gratis Tanpa Domain (URL Sementara)
Jalankan 2 terminal terpisah (URL berubah setiap kali restart):
```bash
cloudflared tunnel --url http://192.168.1.100:80
cloudflared tunnel --url http://192.168.1.100:81
```
Catat URL `https://*.trycloudflare.com` untuk Port 80 (`ESP32_BASE_URL`) dan Port 81 (`ESP32_STREAM_URL` ditambah `/stream`).

---

## Langkah 2: Siapkan Proyek & Kredensial di Cloud VPS

1. Clone repositori ke VPS:
   ```bash
   git clone <URL_REPO_ANDA> ~/UAS-IOT
   cd ~/UAS-IOT
   ```
2. Upload file `serviceAccountKey.json` dari komputer Anda ke `~/UAS-IOT/serviceAccountKey.json` (mis. via `scp`):
   ```bash
   scp serviceAccountKey.json ubuntu@<IP_VPS>:~/UAS-IOT/
   ```
3. Buat file `.env` di `~/UAS-IOT/.env` dari `.env.example`:
   ```bash
   cp .env.example .env
   nano .env
   ```
   Isi nilai pentingnya:
   ```env
   HEADLESS=true
   ESP32_BASE_URL=https://api-esp32.domain-anda.com
   ESP32_STREAM_URL=https://stream-esp32.domain-anda.com/stream
   BOT_TOKEN=<TOKEN_BOT_TELEGRAM>
   CHAT_ID=<CHAT_ID_PEMILIK>
   FIREBASE_ENABLED=true
   FIREBASE_CRED_PATH=serviceAccountKey.json
   ```

---

## Langkah 3: Jalankan Program di VPS (Pilih Docker atau systemd)

### Pilihan A — Docker Compose (Paling Rapi & Praktis)
```bash
cd ~/UAS-IOT
mkdir -p data
docker compose up -d --build
docker compose logs -f
```
- Database SQLite, jadwal, dan foto tersimpan persisten di folder `./data`.
- Untuk berhenti: `docker compose down`.

### Pilihan B — Tanpa Docker (`venv` + `systemd`)
```bash
sudo apt update && sudo apt install -y python3-venv python3-pip
cd ~/UAS-IOT
python3 -m venv venv
source venv/bin/activate
pip install -r requirements-server.txt
```
Salin unit service (sesuaikan `User=` dan path jika bukan `ubuntu`):
```bash
sudo cp deploy/keamanan-iot.service /etc/systemd/system/keamanan-iot.service
sudo systemctl daemon-reload
sudo systemctl enable --now keamanan-iot
sudo journalctl -u keamanan-iot -f
```

---

## Langkah 4: Terapkan Aturan Keamanan Firestore (`firestore.rules`)

1. Buka **Firebase Console -> Authentication -> Users**, salin **User UID** akun pemilik Anda.
2. Buka file `firestore.rules` di proyek ini, ganti placeholder UID pemilik dengan UID asli Anda.
3. Publish rules:
   - Via **Firebase Console -> Firestore Database -> Rules** (tempel isi `firestore.rules` lalu klik **Publish**), **atau**
   - Via CLI: `firebase deploy --only firestore:rules`.

---

## Langkah 5: Build Aplikasi Flutter untuk HP (Online di Mana Saja)

Di komputer pengembangan Anda:
```bash
cd app_keamanan
flutterfire configure
flutter build apk --release
```
Instal `app_keamanan/build/app/outputs/flutter-apk/app-release.apk` ke HP Android Anda. Uji dari paket data seluler (4G/5G): buka tab **Perintah**, tekan `/status`, `/foto`, atau `/buzzer` dan pastikan ESP32-CAM langsung merespon.
