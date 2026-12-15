# Panduan Deploy Gratis di Hugging Face Spaces (Tanpa VPS & Tanpa Kartu Kredit)

Panduan klik-per-klik untuk menjalankan **Cloud Server B2** (`cloud_server.py` + `yolov8n-pose.pt` + Firebase + Telegram) secara **GRATIS** di **Hugging Face Spaces** (2 vCPU, **16 GB RAM**, otomatis dapat URL **HTTPS** permanen).

---

## Langkah 1: Buat Space Baru di Hugging Face

1. Daftar / login di [huggingface.co](https://huggingface.co).
2. Buka [huggingface.co/new-space](https://huggingface.co/new-space).
3. Isi formulir:
   - **Space name:** mis. `keamanan-ruangan-iot`
   - **License:** bebas (mis. `mit`)
   - **Select the Space SDK:** pilih **Docker** → lalu pilih template **Blank**
   - **Space hardware:** pilih **CPU basic · 2 vCPU · 16 GB · FREE**
   - **Visibility:** pilih **Public**
     > **Kenapa Public tetap aman?**
     > Karena ESP32-CAM tidak mengirim token Hugging Face saat menghubungi endpoint. Semua rahasia (`BOT_TOKEN`, `CHAT_ID`, `FIREBASE_CRED_JSON`, `CLOUD_DEVICE_KEY`) disimpan di **Space Secrets** (terenkripsi, tidak terlihat oleh siapa pun), dan endpoint ESP32 (`/api/device/*`) dikunci oleh header `X-Device-Key` (`CLOUD_DEVICE_KEY`).
4. Klik **Create Space**.

---

## Langkah 2: Upload 7 File Proyek ke Space (Cukup Lewat Web Browser!)

Di halaman Space Anda, klik tab **Files** → klik **+ Add file** → **Upload files**, lalu upload **7 file berikut** dari folder proyek Anda:

1. `deploy/hf_space/Dockerfile` *(pastikan di root Space namanya `Dockerfile`)*
2. `deploy/hf_space/README.md` *(menimpa `README.md` bawaan Space agar `app_port: 7860` aktif)*
3. `requirements-server.txt`
4. `cloud_server.py`
5. `monitor_yolo_pir.py`
6. `firebase_sync.py`
7. `yolov8n-pose.pt`

> **JANGAN PERNAH upload** `.env` maupun `serviceAccountKey.json` ke tab Files! Keduanya dimasukkan lewat **Secrets** pada Langkah 3.

Klik **Commit changes to main**.

---

## Langkah 3: Masukkan Kredensial Rahasia di Space Secrets

1. Di halaman Space Anda, klik tab **Settings**.
2. Gulir ke bagian **Variables and secrets**.
3. Klik **New secret** satu per satu untuk menambahkan 4 secret ini:

| Name | Value (Isi) |
|---|---|
| `CLOUD_DEVICE_KEY` | Buat kata kunci acak panjang (mis. 24–32 huruf/angka bebas, simpan untuk dimasukkan ke Arduino IDE) |
| `FIREBASE_CRED_JSON` | Buka `serviceAccountKey.json` dengan Notepad, **Ctrl+A → Ctrl+C**, lalu tempel seluruh isinya (`{ "type": "service_account", ... }`) |
| `BOT_TOKEN` | Token bot Telegram dari BotFather |
| `CHAT_ID` | Chat ID pemilik Telegram |

4. Setelah semua secret disimpan, Space akan otomatis mulai **Building** (~3–5 menit untuk instal PyTorch CPU + Ultralytics).
5. Klik tab **Logs** untuk memantau prosesnya. Jika berhasil, status Space berubah menjadi hijau **Running** dan di log muncul:
   `[CLOUD] Cloud Server B2 aktif di 0.0.0.0:7860 (menunggu koneksi ESP32-CAM).`

---

## Langkah 4: Cek URL HTTPS Space Anda

URL langsung Space Anda berformat:
```text
https://<username-hf-anda>-<nama-space-anda>.hf.space
```
*(Bisa dilihat juga dari menu titik tiga `⋮` → **Embed this Space** → bagian **Direct URL**).*

Buka `https://<username>-<nama-space>.hf.space/health` di browser. Harus muncul:
```json
{
  "ok": true,
  "service": "keamanan-ruangan-iot",
  "mode": "cloud_b2",
  "esp32_online": false,
  "frame_age_s": null
}
```

---

## Langkah 5: Hubungkan ESP32-CAM di Arduino IDE

Buka `sketch_dec10a/sketch_dec10a.ino` di Arduino IDE, ganti baris 12–13 dan 19–20:
```cpp
const char *ssid = "NAMA_WIFI_BERINTERNET";
const char *password = "PASSWORD_WIFI";

const char *cloudServerUrl = "https://<username>-<nama-space>.hf.space";
const char *cloudDeviceKey = "<SAMA_PERSIS_DENGAN_SECRET_CLOUD_DEVICE_KEY>";
```
Upload ke **AI Thinker ESP32-CAM** (Partition Scheme: `Huge APP (3MB No OTA/1MB SPIFFS)`), lepas jumper `GPIO0-GND`, tekan **RST**, dan cek Serial Monitor (`115200`).

Refresh kembali `/health` di browser — `esp32_online` sekarang harus berubah menjadi **`true`**!

---

## Langkah 6: Publish `firestore.rules` & Uji dari Aplikasi Flutter

1. Ganti `<OWNER_UID>` di `firestore.rules` dengan User UID akun Anda (dari Firebase Console → Authentication → Users) lalu **Publish** di Firestore Rules.
2. Instal APK Flutter di HP (`flutter build apk --release`), matikan laptop, pakai paket data 4G/5G, lalu uji `/status`, `/foto`, `/buzzer`, dan `/flash_on` di tab **Perintah**.

---

## Tips Agar Space Tidak Pernah Tidur (Opsional)
Hugging Face Spaces gratis hanya tidur jika **48 jam** tanpa traffic HTTP. Selama ESP32-CAM menyala, heartbeat tiap 1 detik otomatis membuatnya selalu aktif. Jika ingin Space tetap bangun bahkan saat ESP32 dimatikan beberapa hari, buat monitor HTTP gratis di [uptimerobot.com](https://uptimerobot.com) untuk mem-ping `https://<username>-<nama-space>.hf.space/health` setiap 5 menit.
