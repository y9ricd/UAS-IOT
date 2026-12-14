# Panduan Deploy Cloud VPS (Cara B2: 100% Tanpa Laptop / Tunnel Lokal)

Pada **Cara B2**, ESP32-CAM cukup terhubung ke WiFi/hotspot internet mana saja dan langsung mengirim status PIR + frame JPEG ke **Cloud VPS** Anda (`cloud_server.py`), sekaligus menarik antrean perintah (`/foto`, `/buzzer`, `/flash_on`, `/flash_off`, `/flash_auto`) dari respon heartbeat. **Tidak perlu laptop, Raspberry Pi, atau Cloudflare Tunnel di lokasi ESP32.**

```text
[ESP32-CAM] ──(HTTPS/HTTP POST heartbeat & frame)──▶ [Cloud VPS: cloud_server.py + YOLOv8]
            ◀──(Respon baris CMD: buzzer/flash/foto)──               ▲
                                                                     │
                                                     [Firebase Firestore & Telegram]
                                                                     ▲
                                                                     │
                                                     [Aplikasi Flutter di HP (4G/WiFi)]
```

---

## Langkah 1: Siapkan Cloud VPS (Ubuntu 22.04/24.04, RAM >= 2 GB)

1. Clone repo ke VPS:
   ```bash
   git clone <URL_REPO_ANDA> ~/UAS-IOT
   cd ~/UAS-IOT
   ```
2. Upload file `serviceAccountKey.json` ke `~/UAS-IOT/serviceAccountKey.json`.
3. Buat kunci rahasia perangkat yang acak (misal 32 karakter):
   ```bash
   openssl rand -hex 24
   ```
4. Buat `.env` dari `.env.example` dan isi:
   ```env
   CLOUD_DEVICE_KEY=<HASIL_OPENSSL_RAND_DI_ATAS>
   CLOUD_PORT=8000
   CLOUD_DOMAIN=iot.domain-anda.com   # opsional jika pakai domain + Caddy HTTPS

   BOT_TOKEN=<TOKEN_BOT_TELEGRAM>
   CHAT_ID=<CHAT_ID_PEMILIK>
   FIREBASE_ENABLED=true
   FIREBASE_CRED_PATH=serviceAccountKey.json
   ```

---

## Langkah 2: Jalankan `cloud_server.py` di VPS

### Pilihan A — Docker Compose + HTTPS Otomatis (Caddy)
Jika sudah punya domain (DNS A record diarahkan ke IP VPS, buka port 80 & 443 di firewall VPS):
```bash
mkdir -p data
docker compose -f docker-compose.cloud.yml up -d --build
docker compose -f docker-compose.cloud.yml logs -f keamanan-cloud
```

Jika **belum punya domain** (tes cepat lewat `http://<IP_VPS>:8000`, pastikan port `8000` terbuka di firewall VPS):
```bash
mkdir -p data
docker compose -f docker-compose.cloud.yml up -d --build keamanan-cloud
docker compose -f docker-compose.cloud.yml logs -f keamanan-cloud
```

### Pilihan B — Tanpa Docker (`venv` + `systemd`)
```bash
sudo apt update && sudo apt install -y python3-venv python3-pip
cd ~/UAS-IOT
python3 -m venv venv
source venv/bin/activate
pip install -r requirements-server.txt
mkdir -p data

sudo cp deploy/keamanan-cloud.service /etc/systemd/system/keamanan-cloud.service
sudo systemctl daemon-reload
sudo systemctl enable --now keamanan-cloud
sudo journalctl -u keamanan-cloud -f
```

### Cek Kesehatan Server
Buka di browser:
- `https://iot.domain-anda.com/health` (atau `http://<IP_VPS>:8000/health`)
Harus muncul:
```json
{"ok": true, "mode": "cloud_b2", "esp32_online": false, "frame_age_s": null}
```

---

## Langkah 3: Isi URL & Kunci di Firmware ESP32-CAM (`sketch_dec10a.ino`)

Buka `sketch_dec10a/sketch_dec10a.ino` di Arduino IDE, lalu isi 2 baris di bagian `KONFIGURASI CLOUD VPS (CARA B2)`:
```cpp
const char *cloudServerUrl = "https://iot.domain-anda.com"; // atau "http://<IP_VPS>:8000"
const char *cloudDeviceKey = "<SAMAKAN_DENGAN_CLOUD_DEVICE_KEY_DI_ENV_VPS>";
```
Upload ke **AI Thinker ESP32-CAM** (tidak butuh instal library tambahan apa pun — semua pakai library bawaan core `esp32`).

Buka Serial Monitor (`115200 baud`):
- Akan muncul `[CLOUD] Mode Cloud VPS (Cara B2) aktif -> ...`
- Cek ulang `/health` di browser: `esp32_online` berubah menjadi `true` dan `frame_age_s` bernilai `< 2.0`.

> **Catatan:** Mode lokal ESP32 (`/status`, `/flash`, `/buzzer`, `/capture`, `:81/stream`) tetap aktif; jika ingin kembali ke mode lokal murni, cukup kosongkan kembali `cloudServerUrl = "";`.

---

## Langkah 4: Publish `firestore.rules` & Install APK Flutter

1. Ganti `<OWNER_UID>` di `firestore.rules` dengan **User UID** akun Anda dari **Firebase Console -> Authentication -> Users**, lalu Publish di **Firestore Database -> Rules**.
2. Build & install APK Flutter di HP (`cd app_keamanan && flutter build apk --release`).
3. Uji dengan **mematikan laptop Anda sepenuhnya** dan memakai paket data seluler (4G/5G) di HP:
   - Buka tab **Perintah**, tekan `/status`, `/buzzer`, `/flash_on`, `/flash_auto`, dan `/foto`.
   - ESP32-CAM akan merespon dalam ~1–2 detik, dan deteksi orang tetap masuk ke **Riwayat** aplikasi + Telegram secara otomatis!
