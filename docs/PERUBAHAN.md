# Catatan Perubahan Proyek Keamanan Ruangan ESP32-CAM + YOLOv8 + PIR

Dokumen ini mencatat seluruh perubahan pada proyek keamanan ruangan (`sketch_dec10a/sketch_dec10a.ino`, `monitor_yolo_pir.py`, konfigurasi `.env`, `.env.example`, dan `.gitignore`), daftar library yang dibutuhkan, hasil uji parameter YOLO, serta panduan pengujian.

> **Catatan Keamanan:** Token bot Telegram tidak dicantumkan di dokumen ini. Semua nilai sensitif disimpan di file `.env` yang dikecualikan melalui `.gitignore`.

---

## Daftar Library yang Perlu Diinstal

### 1. Python (Laptop / PC)
Instalasi melalui `pip`:
```bash
pip install ultralytics opencv-python requests numpy python-dotenv
```
- `ultralytics` (teruji di `8.4.231`): menjalankan deteksi & tracking objek YOLOv8 (`yolov8n.pt`).
- `opencv-python` (teruji di `5.1.0.95`): membaca stream MJPEG (`cv2.VideoCapture`), decode JPEG snapshot, menggambar bounding box/HUD, dan menampilkan jendela monitor.
- `requests` (teruji di `2.34.2`): komunikasi HTTP ke ESP32-CAM (`/status`, `/flash`, `/buzzer`, `/capture`) dan Telegram Bot API (`getUpdates`, `sendMessage`, `sendPhoto`, `setMyCommands`).
- `numpy` (teruji di `2.5.5`): buffer array frame OpenCV.
- `python-dotenv` *(opsional)*: membaca file `.env`. Jika belum terinstal, `monitor_yolo_pir.py` tetap bisa membaca `.env` melalui parser bawaan `muat_env_file()`.

### 2. Arduino / ESP32-CAM (IDE Arduino)
Board package & library bawaan ESP32 (`esp32` by Espressif Systems):
- `WiFi.h` (bawaan core ESP32)
- `esp_camera.h` (bawaan core ESP32)
- `esp_http_server.h` (bawaan core ESP32)
- `soc/soc.h` dan `soc/rtc_cntl_reg.h` (bawaan core ESP32)

Pin tetap yang dipertahankan: `PIR_PIN=13`, `BUZZER_PIN=14`, `LDR_PIN=15`, `FLASH_LED_PIN=4`.

---

## Ringkasan Perubahan Per File

### A. `sketch_dec10a/sketch_dec10a.ino`

#### 1. Logika PIR & Buzzer Mandiri Non-Blocking (`millis()`)
- **Bagian:** Variabel global, `PirBuzzerState`, `updatePirAndBuzzer()`, `buzzer_handler()`, `loop()`
- **Sebelum:** `loop()` hanya memperbarui `lastPirHighMs` dan mematikan `buzzerOffTime` dengan `delay(20)` (serta `delay(2000)` saat WiFi putus). Tidak ada bunyi buzzer otomatis di ESP32 saat PIR mendeteksi gerakan; bunyi buzzer sebelumnya dipicu dari Python.
- **Sesudah:**
  - Ditambahkan state machine `PirBuzzerState` (`PIR_BUZ_IDLE`, `PIR_BUZ_BEEP1_ON`, `PIR_BUZ_BEEP1_OFF`, `PIR_BUZ_BEEP2_ON`, `PIR_BUZ_WAIT_2S`) berbasis `millis()` tanpa `delay()` di `loop()`.
  - Saat `PIR_PIN == HIGH`, buzzer berbunyi pola **"tit tit"** (`100 ms` nyala, `100 ms` mati, `100 ms` nyala), jeda `2000 ms`, lalu berulang selama PIR masih mendeteksi gerakan.
  - Saat `PIR_PIN == LOW`, state direset ke `PIR_BUZ_IDLE` dan buzzer langsung dimatikan (`LOW`).
  - Endpoint `/buzzer?ms=...` menggunakan `manualBuzzerActive` dan `manualBuzzerOffMs` agar tes buzzer manual tetap berjalan tanpa bentrok dengan pola PIR.
  - Reconnect WiFi di `loop()` menggunakan interval `millis()` (`WIFI_RETRY_MS = 5000`) tanpa `delay(2000)` dan tidak memblokir `updatePirAndBuzzer()`.
- **Alasan:** Agar sistem alarm PIR + buzzer berjalan mandiri di ESP32 walaupun tanpa laptop/WiFi, serta agar stream kamera MJPEG/HTTP server tidak macet oleh `delay()`.
- **Cara Mengetesnya:**
  1. Unggah `sketch_dec10a.ino` ke ESP32-CAM AI-Thinker.
  2. Matikan laptop/script Python (atau putuskan WiFi), tunggu 15 detik kalibrasi PIR.
  3. Gerakkan tangan di depan sensor PIR (pin 13): buzzer (pin 14) harus berbunyi "tit tit" lalu jeda 2 detik dan berulang.
  4. Diamkan ruangan hingga PIR `LOW`: buzzer harus langsung berhenti.
  5. Saat stream `:81/stream` dibuka, pastikan video tetap lancar saat buzzer berbunyi.

#### 2. Log Status PIR di Serial Monitor Hanya Saat Berubah
- **Bagian:** Variabel `lastPirLogged`, `setup()`, dan `updatePirAndBuzzer()`
- **Sebelum:** Status PIR tidak dicetak di Serial Monitor saat `loop()` berjalan.
- **Sesudah:** Mencetak `"PIR: GERAK TERDETEKSI"` atau `"PIR: TIDAK ADA GERAKAN"` ke Serial Monitor pada status awal setelah kalibrasi dan selanjutnya hanya ketika nilai `digitalRead(PIR_PIN)` berubah.
- **Alasan:** Memudahkan pemantauan langsung di Serial Monitor tanpa memenuhi log dengan cetakan berulang setiap iterasi loop.
- **Cara Mengetesnya:** Buka Serial Monitor `115200 baud`, amati pesan hanya muncul satu kali setiap kali PIR berubah antara `LOW` dan `HIGH`.

#### 3. Timeout WiFi Saat Boot untuk Mode Mandiri
- **Bagian:** `setup()` bagian koneksi WiFi & kalibrasi PIR
- **Sebelum:** `while (WiFi.status() != WL_CONNECTED)` menunggu tanpa batas waktu menggunakan `delay(500)`.
- **Sesudah:** Menunggu koneksi WiFi maksimal `15000 ms` menggunakan `millis()` + `vTaskDelay`. Jika WiFi belum tersedia saat boot, ESP32 tetap lanjut menginisialisasi PIR, kamera, dan server, lalu mencoba reconnect periodik di `loop()`.
- **Alasan:** Memastikan mode mandiri PIR + buzzer tetap aktif meskipun hotspot/router sedang mati.
- **Cara Mengetesnya:** Nyalakan ESP32-CAM saat WiFi tujuan dimatikan; setelah ~15 detik + 15 detik kalibrasi PIR, ESP32 harus tetap masuk mode siap dan PIR tetap memicu buzzer.

---

### B. `.env`, `.env.example`, dan `.gitignore`

#### 4. Pemisahan Kredensial dan Parameter Konfigurasi
- **Bagian:** File baru `.env`, `.env.example`, `.gitignore`
- **Sebelum:** `ESP32_IP`, `BOT_TOKEN`, dan `CHAT_ID` ditulis langsung (hardcode) di `monitor_yolo_pir.py`. Tidak ada `.env`, `.env.example`, maupun `.gitignore`.
- **Sesudah:**
  - `.env`: menyimpan `ESP32_IP`, `BOT_TOKEN`, `CHAT_ID`, serta parameter opsional `CONF_THRESH`, `IMG_SZ`, `COOLDOWN_S`, `USE_PIR_FUSION`.
  - `.env.example`: template konfigurasi tanpa nilai sensitif asli.
  - `.gitignore`: mengecualikan `.env`, `__pycache__/`, `*.py[cod]`, log, dan folder `runs/`.
- **Alasan:** Mencegah kebocoran token bot Telegram, chat ID pemilik, dan IP lokal ke repositori, serta memudahkan perubahan konfigurasi tanpa menyunting kode Python.
- **Cara Mengetesnya:** Pastikan `.env` berisi kredensial valid, `.env.example` hanya berisi placeholder, dan jalankan `python monitor_yolo_pir.py` (atau cek `test_muat_env_file`).

---

### C. `monitor_yolo_pir.py`

#### 5. Pemuat `.env` & Argumen CLI (`conf`, `imgsz`, `ip`)
- **Bagian:** `muat_env_file()`, bagian `KONFIGURASI`, dan `parse_args()`
- **Sebelum:** Variabel konfigurasi hardcoded di baris 10–17; `imgsz` tidak dikonfigurasi secara eksplisit pada `model.track()`.
- **Sesudah:** Konfigurasi dibaca dari `.env` (via `python-dotenv` atau parser bawaan) dan dapat di-override lewat argumen CLI `--conf`, `--imgsz`, `--ip`. Nilai `CONF_THRESH` dan `IMG_SZ` diteruskan ke `model.track(..., conf=CONF_THRESH, imgsz=IMG_SZ)`.
- **Alasan:** Memudahkan eksperimen dan penyesuaian akurasi vs kecepatan (`confidence` dan `imgsz`) tanpa mengubah kode sumber.
- **Cara Mengetesnya:** Jalankan `python monitor_yolo_pir.py --conf 0.5 --imgsz 480` atau ubah `CONF_THRESH` / `IMG_SZ` di `.env` lalu amati HUD dan log startup.

#### 6. Hapus Bunyi Buzzer Otomatis dari Python (Tes Manual Tetap Ada)
- **Bagian:** `main()` blok pemicu alert & `bunyikan_buzzer()`
- **Sebelum:** Saat deteksi alert terpenuhi, Python memanggil `bunyikan_buzzer(400)` secara otomatis ke ESP32.
- **Sesudah:** Pemanggilan `bunyikan_buzzer(400)` pada blok alert otomatis dihapus (hanya mengirim foto ke Telegram). Tombol keyboard `[b]` dan perintah Telegram `/buzzer` tetap memanggil `bunyikan_buzzer(300)` untuk tes manual.
- **Alasan:** Mencegah bentrokan kontrol buzzer antara logika mandiri ESP32 dan trigger otomatis dari Python.
- **Cara Mengetesnya:** Trigger deteksi orang di depan kamera saat Python berjalan -> buzzer hanya mengikuti logika PIR di ESP32 (tidak ada `/buzzer?ms=400` dari Python). Tekan `b` di jendela monitor atau kirim `/buzzer` di Telegram -> buzzer berbunyi 300 ms.

#### 7. Tampilan Layar (HUD) PIR, YOLO Terpisah, FPS, dan Umur Frame
- **Bagian:** `main()` bagian HUD OpenCV (`cv2.putText`)
- **Sebelum:** Menampilkan `"PIR: GERAK!"` / `"PIR: AMAN"` dan `"Orang: {person_count}"` dalam dua baris tanpa FPS maupun umur frame.
- **Sesudah:**
  - Status PIR: `"PIR: GERAK TERDETEKSI"` / `"PIR: TIDAK ADA GERAKAN"`.
  - Status YOLO terpisah: `"ORANG: ADA (jumlah)"` / `"ORANG: TIDAK ADA"`.
  - Menampilkan `FPS` (rata-rata halus) dan `Umur` frame dalam detik (`Umur: X.XXs`), serta nilai aktif `conf` dan `imgsz`.
- **Alasan:** Memberi visibilitas real-time terhadap kondisi sensor PIR, hasil validasi YOLO, performa inferensi, dan kesegaran frame.
- **Cara Mengetesnya:** Jalankan `monitor_yolo_pir.py` dengan ESP32-CAM aktif; periksa seluruh teks di 3 baris HUD terbaca jelas pada frame VGA 640x480.

#### 8. Validasi Orang Minimal 3 dari 5 Frame Terakhir (`PersonValidator`)
- **Bagian:** Kelas baru `PersonValidator` dan pemakaiannya di `main()`
- **Sebelum:** Setiap 1 frame yang mendeteksi `person_count > 0` langsung dianggap ada orang dan memicu alert.
- **Sesudah:** `PersonValidator` menyimpan riwayat 5 frame terakhir (`deque(maxlen=5)`); orang hanya dianggap valid jika terdeteksi di minimal 3 dari 5 frame terakhir (`hits >= 3`). Riwayat di-reset saat frame basi (> 3 detik).
- **Alasan:** Mengurangi false positive sesaat (blip 1–2 frame) dan menjaga kestabilan status deteksi.
- **Cara Mengetesnya:** Terverifikasi melalui unit test `test_person_validator_3_of_5`; di alat nyata, objek sekilas 1 frame tidak memicu alert Telegram.

#### 9. Auto-Reconnect Stream & Penolakan Frame Basi (> 3 Detik)
- **Bagian:** `ESP32CameraReader` dan pengecekan `frame_age > MAX_FRAME_AGE_S` di `main()`
- **Sebelum:** Jika koneksi MJPEG Port 81 putus di tengah jalan, `cap.read()` hanya `time.sleep(0.05)` selamanya tanpa reconnect; `get_frame()` tidak mencatat waktu terima frame.
- **Sesudah:**
  - `ESP32CameraReader` menyimpan `frame_ts = time.monotonic()` setiap kali frame diterima.
  - Jika Port 81 gagal/macet > 3 detik, reader menutup `VideoCapture`, mencatat error di terminal, dan mengulang koneksi otomatis (serta fallback ke Snapshot Port 80 dan reconnect kembali jika Port 80 gagal > 6 detik).
  - Di `main()`, jika `frame_age > 3.0` detik, `model.track()` tidak dijalankan, validator di-reset, dan layar menampilkan peringatan `FRAME BASI (...s > 3s) - ANALISIS DIJEDA`.
- **Alasan:** Mencegah YOLO menganalisis gambar lama saat stream terputus dan memulihkan koneksi otomatis ketika ESP32 kembali online.
- **Cara Mengetesnya:** Cabut daya ESP32-CAM saat monitoring berjalan -> setelah 3 detik muncul peringatan frame basi dan log reconnect di terminal; nyalakan kembali ESP32-CAM -> stream tersambung ulang otomatis.

#### 10. Bot Telegram Interaktif (Keyboard, Menu Perintah, Keamanan Pemilik, Thread Terpisah)
- **Bagian:** `TELEGRAM_KEYBOARD`, `TELEGRAM_COMMANDS`, `set_menu_perintah_telegram()`, `tangani_perintah_telegram()`, `loop_polling_telegram()`
- **Sebelum:** Hanya mengirim foto satu arah (`kirim_foto_telegram`), tanpa polling perintah, tanpa tombol keyboard, tanpa menu perintah.
- **Sesudah:**
  - Polling Telegram berjalan di thread daemon terpisah (`loop_polling_telegram`) dengan long polling (`timeout=15`) agar tidak membuat video lag.
  - Mendaftarkan 8 perintah ke menu BotFather via `setMyCommands` dan menyertakan `ReplyKeyboardMarkup` pada balasan: `/foto`, `/status`, `/flash_on`, `/flash_off`, `/flash_auto`, `/buzzer`, `/mode`, `/bantuan` (serta `/start` -> bantuan).
  - Memverifikasi `str(chat.id) == str(CHAT_ID)` sehingga hanya pemilik yang dilayani; pengirim lain diabaikan dan dicatat di log.
  - Saat startup, seluruh update lama di-flush terlebih dahulu (`offset = update_id + 1`) dan pesan dengan `date < startup_epoch - 2` diabaikan.
- **Alasan:** Memungkinkan kendali jarak jauh lewat Telegram secara aman tanpa mengganggu frame rate video dan tanpa mengeksekusi perintah lama saat bot baru dinyalakan.
- **Cara Mengetesnya:**
  1. Kirim `/bantuan` saat script mati, lalu jalankan `monitor_yolo_pir.py` -> pesan lama harus diabaikan.
  2. Setelah siap, uji seluruh tombol keyboard `/bantuan`, `/status`, `/foto`, `/flash_on`, `/flash_off`, `/flash_auto`, `/buzzer`, `/mode` dari akun Telegram pemilik.
  3. Coba kirim perintah dari akun Telegram lain -> harus diabaikan.

#### 11. Penghapusan Penyembunyian Error (`except: pass`)
- **Bagian:** `ESP32CameraReader`, `kontrol_flash()`, `bunyikan_buzzer()`, `loop_polling_sensor()`, `loop_polling_telegram()`, `kirim_foto_telegram()`, `kirim_pesan_telegram()`
- **Sebelum:** `kontrol_flash()`, `bunyikan_buzzer()`, `loop_polling_sensor()`, dan fallback Snapshot Port 80 menelan `requests.RequestException` secara diam-diam (`pass` atau `time.sleep`).
- **Sesudah:** Seluruh blok `except` menangkap exception spesifik (`requests.RequestException`, `ValueError`, `OSError`) dan mencetak pesan error yang jelas beserta detail exception ke terminal (dengan pembatasan frekuensi log pada loop polling agar terminal tetap terbaca). Tidak ada `except:` atau `except ...: pass`.
- **Alasan:** Memudahkan troubleshooting saat ESP32 offline, IP salah, atau koneksi Telegram bermasalah.
- **Cara Mengetesnya:** Jalankan `monitor_yolo_pir.py` saat ESP32 dimatikan atau uji dengan mock timeout (`test_kontrol_flash_error_not_hidden`, `test_bunyikan_buzzer_sync_error_not_hidden`); pesan error harus tampil di terminal.

---

## Hasil Uji Nilai `confidence` dan `imgsz` pada `yolov8n.pt`

Pengujian dijalankan langsung menggunakan `yolov8n.pt` pada mesin ini (**CPU**, `torch.cuda.is_available() == False`) terhadap dua gambar uji lokal dari aset Ultralytics (`bus.jpg` 1080x810 dan `zidane.jpg` 720x1280), masing-masing dirata-rata dari 5 kali inferensi setelah warmup:

| Gambar Uji | `imgsz` | `conf` | Jumlah Orang Terdeteksi | Skor Confidence | Rata-rata Waktu Inferensi | Estimasi Kecepatan |
|---|---:|---:|---:|---|---:|---:|
| `bus.jpg` | 320 | 0.25 | 3 | `[0.849, 0.75, 0.635]` | 34.2 ms | ~29.3 FPS |
| `bus.jpg` | 320 | 0.45 | 3 | `[0.849, 0.75, 0.635]` | 28.0 ms | ~35.7 FPS |
| `bus.jpg` | 320 | 0.65 | 2 | `[0.849, 0.75]` | 28.6 ms | ~35.0 FPS |
| `bus.jpg` | 480 | 0.25 | 3 | `[0.873, 0.858, 0.813]` | 48.5 ms | ~20.6 FPS |
| `bus.jpg` | 480 | 0.45 | 3 | `[0.873, 0.858, 0.813]` | 41.4 ms | ~24.2 FPS |
| `bus.jpg` | 480 | 0.65 | 3 | `[0.873, 0.858, 0.813]` | 40.3 ms | ~24.8 FPS |
| `bus.jpg` | 640 | 0.25 | 4 | `[0.866, 0.853, 0.825, 0.261]` | 54.3 ms | ~18.4 FPS |
| `bus.jpg` | 640 | 0.45 | 3 | `[0.866, 0.853, 0.825]` | 53.6 ms | ~18.7 FPS |
| `bus.jpg` | 640 | 0.65 | 3 | `[0.866, 0.853, 0.825]` | 52.7 ms | ~19.0 FPS |
| `zidane.jpg` | 320 | 0.25 | 2 | `[0.807, 0.788]` | 27.5 ms | ~36.4 FPS |
| `zidane.jpg` | 320 | 0.45 | 2 | `[0.807, 0.788]` | 25.2 ms | ~39.7 FPS |
| `zidane.jpg` | 320 | 0.65 | 2 | `[0.807, 0.788]` | 29.2 ms | ~34.3 FPS |
| `zidane.jpg` | 480 | 0.25 | 3 | `[0.894, 0.864, 0.322]` | 39.5 ms | ~25.3 FPS |
| `zidane.jpg` | 480 | 0.45 | 2 | `[0.894, 0.864]` | 33.5 ms | ~29.8 FPS |
| `zidane.jpg` | 480 | 0.65 | 2 | `[0.894, 0.864]` | 33.9 ms | ~29.5 FPS |
| `zidane.jpg` | 640 | 0.25 | 2 | `[0.836, 0.819]` | 53.2 ms | ~18.8 FPS |
| `zidane.jpg` | 640 | 0.45 | 2 | `[0.836, 0.819]` | 44.7 ms | ~22.4 FPS |
| `zidane.jpg` | 640 | 0.65 | 2 | `[0.836, 0.819]` | 45.4 ms | ~22.0 FPS |

**Kesimpulan Pengamatan:**
- `imgsz=320` paling cepat (~29–40 FPS di CPU), tetapi pada `bus.jpg` dengan `conf=0.65` satu orang (skor `0.635`) mulai terlewat.
- `imgsz=480, conf=0.45` memberi keseimbangan sangat baik antara kecepatan (~24–30 FPS di CPU) dan skor confidence tinggi (`0.813–0.894`).
- `imgsz=640` (~18–22 FPS di CPU) paling sensitif untuk objek kecil/jauh, namun jika `conf=0.25` ikut meloloskan deteksi berkeyakinan rendah (`0.261` pada `bus.jpg`, `0.322` pada `zidane.jpg` di `imgsz=480`).
- Default `.env` disetel ke `CONF_THRESH=0.45` dan `IMG_SZ=640`, dan dapat langsung diubah ke `480` atau `320` bila menginginkan FPS lebih tinggi.

---

## Pembaruan Tahap 2 (Hasil Uji Lapangan: Buzzer PIR+YOLO, `/buzzer` Telegram, dan Flash Otomatis)

### D. `sketch_dec10a/sketch_dec10a.ino`

#### 12. Hapus Buzzer Otomatis dari PIR & Tambah Endpoint `/buzzer?n=<jumlah>` Non-Blocking (`millis()`)
- **Bagian:** Variabel buzzer (`buzzerMux`, `buzzerPatternActive`, dll.), `buzzer_handler()`, `updatePirStatus()`, `updateBuzzer()`, `loop()`
- **Sebelum:** ESP32 memiliki `PirBuzzerState` yang otomatis membunyikan buzzer "tit tit" tiap 2 detik setiap kali `PIR_PIN == HIGH`, sedangkan `/buzzer` hanya menerima parameter `ms=...` untuk 1 kali bunyi.
- **Sesudah:**
  - Seluruh bunyi buzzer otomatis yang dipicu oleh PIR di ESP32 **dihapus** (`updatePirStatus()` hanya memperbarui `lastPirHighMs` untuk `/status` dan mencetak perubahan PIR di Serial Monitor). Tidak ada lagi kode pemicu buzzer otomatis di ESP32 (hanya bunyi 2 kali pendek saat alat baru menyala di `setup()` yang dipertahankan).
  - Endpoint `/buzzer` diperbarui agar mendukung `/buzzer?n=<jumlah>` dengan pola default `100 ms` nyala dan `100 ms` mati berbasis `millis()` (ditambah parameter opsional `on_ms` dan `off_ms` untuk pola 2 kali total 2 detik: `on_ms=700`, `off_ms=600`, serta tetap kompatibel dengan `ms=...`).
  - `updateBuzzer(now)` mengeksekusi pola bunyi secara non-blocking di `loop()` tanpa `delay()` dengan proteksi `portMUX_TYPE`.
- **Alasan:** Keputusan bunyi buzzer otomatis dipindahkan sepenuhnya ke Python agar hanya berbunyi jika **PIR + YOLO** sama-sama mendeteksi, serta mendukung perintah `/buzzer` (3 kali pendek) dari Telegram tanpa mengganggu stream kamera.
- **Cara Mengetesnya:**
  1. Upload ulang `sketch_dec10a.ino` ke ESP32-CAM.
  2. Gerakkan tangan di depan sensor PIR saat Python belum dijalankan -> buzzer harus **diam** (hanya Serial Monitor mencetak `"PIR: GERAK TERDETEKSI"`).
  3. Uji endpoint manual lewat browser: `http://<IP_ESP32>/buzzer?n=3` -> buzzer berbunyi 3 kali pendek (100ms/100ms), lalu berhenti.
  4. Uji endpoint pola alert: `http://<IP_ESP32>/buzzer?n=2&on_ms=700&off_ms=600` -> buzzer berbunyi 0,7s, jeda 0,6s, bunyi 0,7s (total 2 detik), lalu berhenti.

---

### E. `monitor_yolo_pir.py`

#### 13. Logika Buzzer Otomatis (PIR + YOLO Sekali Per ID, Toleransi < 10 Detik, Pola 2 Detik)
- **Bagian:** Konstanta (`REAPPEAR_GRACE_S`, `PIR_TOLERANCE_S`, `ALERT_BUZZER_*`), `TrackedPerson`, `PersonIdentityManager`, `SecurityCoordinator`, dan pemanggilan di `main()`
- **Sebelum:** Python menghapus seluruh pemicu buzzer otomatis dan tidak menyimpan grace period 10 detik atau pencocokan posisi ketika tracker memberi ID baru.
- **Sesudah:**
  - Buzzer otomatis hanya dipanggil jika **mode `PIR + YOLO`** (`fusion_mode=True`), **PIR mendeteksi gerakan** (dengan toleransi waktu `3.0` detik melalui `PIR_TOLERANCE_S`), **DAN YOLO memvalidasi manusia** (`person_valid=True`).
  - PIR saja, kamera saja, atau mode **YOLO Only** tidak membunyikan buzzer otomatis.
  - Saat terpenuhi pertama kali untuk suatu orang baru, Python mengirim `/buzzer?n=2&on_ms=700&off_ms=600` -> bunyi **2 kali dengan total 2 detik** (`0,7 detik` nyala, `0,6 detik` mati, `0,7 detik` nyala), lalu berhenti.
  - `PersonIdentityManager` menjaga identitas orang selama **< 10 detik** (`REAPPEAR_GRACE_S = 10.0`). Jika orang yang sama tetap di tempat (walaupun PIR mati lalu aktif lagi) atau hilang sebentar `< 10 detik` (termasuk jika tracker YOLO memberi nomor ID baru di posisi hampir sama berdasarkan IoU `>= 0.20` atau jarak pusat kotak), `buzzer_alerted` tetap `True` sehingga buzzer **tidak berulang**. Jika pergi `>= 10 detik` lalu kembali, baru dianggap orang baru.
- **Alasan:** Mencegah alarm berulang yang mengganggu saat orang yang sama berada di ruangan atau sempat tertutup/terputus deteksinya sebentar, sambil tetap menangkap kedatangan orang baru.
- **Cara Mengetesnya:**
  1. **PIR saja:** tutup kamera, picu PIR -> buzzer harus diam.
  2. **Kamera saja / Mode YOLO Only:** tampilkan orang di kamera tanpa PIR aktif (atau tekan `p` ke `YOLO Only`) -> buzzer harus diam.
  3. **Orang baru (PIR + YOLO):** masuk ke ruangan di depan kamera & PIR -> buzzer bunyi 2x (0,7s - 0,6s - 0,7s = 2 detik), lalu berhenti.
  4. **Tetap di tempat:** tetap diam di ruangan dan biarkan PIR mati lalu aktif lagi -> buzzer tetap diam.
  5. **Hilang sebentar (< 10 detik):** sembunyi/tutup kamera 4–6 detik lalu muncul lagi di posisi hampir sama -> buzzer tetap diam.
  6. **Pergi lama (>= 10 detik) lalu kembali:** keluar dari jangkauan kamera > 10 detik lalu masuk lagi -> buzzer bunyi sekali lagi.

#### 14. Perintah Telegram `/buzzer` Bunyi 3 Kali Pendek & Balas Status
- **Bagian:** `bunyikan_buzzer()`, `TELEGRAM_COMMANDS`, `buat_teks_bantuan()`, `tangani_perintah_telegram()`
- **Sebelum:** `/buzzer` mengirim `/buzzer?ms=300` (1 kali bunyi).
- **Sesudah:** `/buzzer` (dan tombol keyboard `[b]`) memanggil `bunyikan_buzzer(n=3, on_ms=100, off_ms=100)` yang mengirim `GET /buzzer?n=3&on_ms=100&off_ms=100` ke ESP32. Pada Telegram, pemanggilan dijalankan sinkron di thread Telegram dan membalas eksplisit `"Berhasil: ..."` atau `"Gagal: ..."`.
- **Alasan:** Memenuhi uji manual buzzer 3 kali pendek dengan umpan balik jelas ke pemilik lewat Telegram.
- **Cara Mengetesnya:** Kirim `/buzzer` di chat Telegram pemilik -> ESP32 bunyi 3 kali pendek dan bot membalas berhasil (atau pesan gagal jika ESP32 mati).

#### 15. Flash Otomatis Berbasis YOLO (Tanpa PIR/LDR, Jeda Mati 5 Detik)
- **Bagian:** `AutoFlashController`, `SecurityCoordinator`, `loop_polling_sensor()`, `tangani_perintah_telegram()` (`/flash_auto`), dan kontrol keyboard `[a]`
- **Sebelum:** Auto-flash di `loop_polling_sensor()` menyalakan flash hanya jika `ldr_gelap && pir` dan menahannya 6 detik.
- **Sesudah:**
  - Logika auto-flash di `loop_polling_sensor()` dihapus agar tidak bentrok.
  - `AutoFlashController` menyalakan flash segera saat YOLO mendeteksi manusia (`person_valid=True`), baik ruangan terang maupun gelap, **tidak bergantung pada PIR maupun LDR**.
  - Flash baru dimatikan **5 detik setelah manusia tidak terdeteksi** (`AUTO_FLASH_OFF_DELAY_S = 5.0`) agar tidak berkedip.
  - `/flash_on` dan `/flash_off` (serta `[f]`) mengaktifkan `manual_flash_override = True` untuk mengambil alih flash; `/flash_auto` (serta `[a]`) mengembalikan kontrol ke mode otomatis.
- **Alasan:** Membantu pencahayaan kamera untuk akurasi YOLO ketika manusia terdeteksi di berbagai kondisi cahaya tanpa bergantung pada sensor PIR/LDR.
- **Cara Mengetesnya:**
  1. Pastikan mode flash Auto (`/flash_auto`), sorot orang di ruangan terang maupun gelap -> flash langsung menyala saat orang terdeteksi.
  2. Keluar dari jangkauan kamera -> flash tetap menyala selama ~5 detik lalu mati otomatis.
  3. Kirim `/flash_off` atau `/flash_on` saat ada/tidak ada orang -> status flash mengikuti perintah manual; kirim `/flash_auto` -> kembali mengikuti deteksi manusia.

---

## Status Pengujian

### Sudah Diuji (Di Lingkungan Ini)
1. Pengecekan sintaks Python (`python -m py_compile monitor_yolo_pir.py` dan `ast.parse`) -> lolos tanpa error.
2. Simulasi & unit test logika Python (`test_logic.py`, **14 test case**, semua lolos `OK`):
   - Validasi 3 dari 5 frame (`PersonValidator`) -> lolos.
   - Simulasi **orang baru** + **orang yang sama tetap di tempat** saat PIR mati lalu aktif lagi -> buzzer hanya bunyi 1 kali di awal.
   - Simulasi **hilang sebentar (< 10 detik)** termasuk saat **tracker memberi ID baru di posisi hampir sama** -> buzzer tidak bunyi lagi.
   - Simulasi **pergi lama (>= 10 detik) lalu kembali** -> dianggap orang baru, buzzer bunyi 1 kali lagi.
   - Simulasi **PIR saja** (tidak ada manusia di YOLO), **kamera saja** (PIR mati), dan **mode YOLO Only** -> buzzer diam.
   - Simulasi **toleransi waktu PIR + YOLO** (selisih dalam 3 detik) -> buzzer tetap terpanggil dengan benar.
   - Simulasi **flash otomatis** (nyala terlepas dari PIR/LDR, tetap nyala < 5 detik, mati setelah >= 5 detik tidak ada orang, serta override `/flash_on`/`/flash_off`).
   - Simulasi perintah Telegram **`/buzzer`** (3 kali pendek `n=3, on_ms=100, off_ms=100`, balasan berhasil & gagal saat timeout).
   - Parser `.env`, ekstraksi perintah Telegram, kelengkapan 8 tombol keyboard & menu, error handling tidak disembunyikan, tidak adanya `except:` polos.
3. Benchmark nyata `yolov8n.pt` untuk kombinasi `imgsz` (`320, 480, 640`) dan `conf` (`0.25, 0.45, 0.65`) -> tercatat di tabel di atas.
4. Pemeriksaan statis `sketch_dec10a.ino`: keseimbangan kurung kurawal/biasa (`diff=0`), pin tetap (`13, 14, 15, 4`), tidak ada `PirBuzzerState`, dan tidak ada `delay()` pada `updatePirStatus()`, `updateBuzzer()`, maupun `loop()`.

### Belum Bisa Diuji & Harus Diuji di Alat Nyata (ESP32-CAM + Jaringan + Telegram)
1. Pengujian bunyi buzzer fisik di pin 14: memastikan durasi `0,7s nyala - 0,6s mati - 0,7s nyala` (2 detik) saat PIR+YOLO aktif, bunyi 3 kali pendek saat `/buzzer`, dan buzzer diam total saat hanya PIR yang dipicu tanpa Python/YOLO.
2. Pengujian tracker YOLOv8 nyata di ESP32-CAM untuk memastikan kondisi orang hilang sebentar < 10 detik, pergi >= 10 detik, serta live streaming `:81/stream` / `:80/capture` dan Telegram live.

---

## Pembaruan Tahap 1 (`ATURAN.md`: Flash di Tempat Gelap)

Mengacu pada aturan kerja di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md), Tahap 1 dikerjakan terlebih dahulu dan seluruh itemnya ditandai `[~]` menunggu pengujian langsung di alat nyata.

### F. `sketch_dec10a/sketch_dec10a.ino`

#### 16. PWM Soft-Start LED Flash (Anti-Restart) & Auto-Flash Gelap + PIR (2s Mati, Maks 30s)
- **Bagian:** Konfigurasi LEDC Flash (`initFlashPwm()`, `applyFlashDuty()`), `FlashMode`, `updateFlashControl()`, `flash_handler()`, `status_handler()`, `setup()`, `loop()`
- **Sebelum:**
  - `flash_handler()` memakai `digitalWrite(FLASH_LED_PIN, HIGH/LOW)` langsung (arus penuh 100% mendadak yang rawan membuat tegangan drop dan ESP32 restart).
  - Tidak ada logika auto-flash di ESP32 (`AutoFlashController` sebelumnya berada di Python dan menyalakan flash saat YOLO melihat orang tanpa melihat LDR/PIR).
  - `/status` tidak melaporkan `flash_mode`, `flash_on_ms`, `flash_locked_out`, `flash_pulse`, maupun `uptime_ms`.
- **Sesudah:**
  - **Anti-Restart saat Flash Menyala:** Pin `FLASH_LED_PIN` (GPIO 4) dikendalikan via PWM ESP-IDF (`driver/ledc.h`) pada `LEDC_LOW_SPEED_MODE`, `LEDC_TIMER_1`, `LEDC_CHANNEL_2`, frekuensi `10 kHz` resolusi 8-bit (terpisah dari `LEDC_TIMER_0` / `LEDC_CHANNEL_0` milik kamera). Kecerahan dibatasi pada `FLASH_PWM_MAX = 160` (~63% duty) dengan **soft-start bertahap** (`FLASH_RAMP_STEP = 32` tiap `15 ms`, ~75 ms hingga penuh) agar tidak terjadi lonjakan arus/drop tegangan mendadak saat flash menyala. Ditambahkan pula log `esp_reset_reason()` saat boot dan field `uptime_ms` di `/status`.
  - **Auto-Flash Gelap + PIR di Mode `FLASH_AUTO`:**
    - Flash hanya menyala jika `ldrGelap == true` dan `pirRaw == true` (dengan jeda `FLASH_LDR_SETTLE_MS = 500 ms` setelah padam agar pantulan cahaya flash tidak memicu pembacaan ulang yang berkedip).
    - Saat PIR tidak lagi mendeteksi gerakan (`LOW`), flash tetap menyala selama **2 detik** (`FLASH_PIR_OFF_DELAY_MS = 2000`), lalu mati otomatis.
    - Jika menyala terus hingga **30 detik** (`FLASH_MAX_ON_MS = 30000`), flash mati paksa (`flashLockedOut = true`) dan **tidak menyala lagi sampai PIR sempat nonaktif (`LOW`) lalu aktif ulang (`HIGH`)**.
  - **Dukungan Mode Manual & Pulsa `/foto`:** `/flash?state=on|off|auto|pulse&ms=...|pulse_end` dilindungi `portMUX_TYPE flashMux`. Mode `pulse` menyalakan flash sementara tanpa mengubah `flashMode` (otomatis kembali ke mode sebelumnya saat `pulse_end` atau timeout `ms`).
- **Alasan:** Memenuhi seluruh syarat Tahap 1 secara responsif dan stabil tanpa tergantung delay polling WiFi serta mencegah ESP32 brownout/restart.
- **Cara Mengetesnya:** Lihat rincian Tahap 1 (1.1 s/d 1.6) di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md).

---

### G. `monitor_yolo_pir.py`

#### 17. Sinkronisasi Mode Flash, Jeda Analisis YOLO 0,7 Detik, dan `/foto` Flash Sementara
- **Bagian:** `FLASH_WARMUP_S`, `FOTO_FLASH_PULSE_MS`, `FlashWarmupTracker`, `atur_flash_mode()`, `ambil_status_esp32()`, `ambil_snapshot_esp32()`, `ambil_frame_untuk_foto()`, `tangani_perintah_telegram()`, `buat_teks_status()`, `loop_polling_sensor()`, `main()`
- **Sebelum:**
  - `AutoFlashController` menyalakan/mematikan flash berdasarkan deteksi manusia YOLO tanpa mempertimbangkan LDR/PIR.
  - `model.track()` langsung menganalisis frame segera saat flash menyala (berpotensi menganalisis frame gelap/overexposed sebelum eksposur kamera stabil).
  - `/foto` langsung mengambil frame terakhir dari buffer tanpa menyalakan flash saat kondisi gelap.
- **Sesudah:**
  - `AutoFlashController` berbasis YOLO dihapus dari `SecurityCoordinator` agar tidak bentrok dengan logika auto-flash gelap+PIR di ESP32.
  - Ditambahkan `FlashWarmupTracker` (`FLASH_WARMUP_S = 0.7` detik): setiap kali flash menyala (baik dari auto-flash PIR+gelap, `/flash_on`, maupun pulsa `/foto`), selama umur flash `< 0,7` detik (dihitung dari `flash_on_ms` ESP32 + selisih waktu lokal), `main()` menunda `model.track()`, mereset `PersonValidator`, dan menampilkan status `TUNGGU FLASH STABIL (...s / 0.7s) - ANALISIS DIJEDA`.
  - `/foto` (`ambil_frame_untuk_foto`) membaca `/status` terbaru; jika `ldr_gelap == true` dan `flash == false`, mengirim `/flash?state=pulse&ms=1600`, menunggu ~`0,78` detik agar eksposur kamera stabil, mengambil frame segar (dari stream jika `frm_ts >= pulse_start + 0.7` atau fallback `/capture`), lalu langsung mengirim `/flash?state=pulse_end`.
  - `/flash_on`, `/flash_off`, `/flash_auto` (serta tombol `[f]` dan `[a]`) memakai `atur_flash_mode()` yang menyinkronkan status dengan ESP32 dan menampilkannya di `/status` (termasuk `Uptime` ESP32).
  - Interval `loop_polling_sensor()` dipercepat menjadi `0.20s` agar transisi status flash lebih responsif.
- **Alasan:** Menjamin YOLO hanya menganalisis frame setelah pencahayaan flash stabil (~0,7 detik), foto manual saat gelap tetap terang tanpa membiarkan flash menyala terus, dan kontrol manual `/flash_on`, `/flash_off`, `/flash_auto` tetap bekerja penuh.
- **Cara Mengetesnya:** Lihat rincian Tahap 1 (1.1 s/d 1.6) di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md).

---

### Status Verifikasi Tahap 1 (Lokal, Sebelum Uji Alat Nyata)
- Kompilasi firmware `sketch_dec10a/sketch_dec10a.ino` via `arduino-cli` (`esp32:esp32:esp32cam`, core `3.3.11`): lolos tanpa error (`1023169 bytes` / `32%` program storage, `57416 bytes` / `17%` dynamic memory).
- Sintaks Python (`python -m py_compile monitor_yolo_pir.py`): lolos.
- Unit test Python (`test_tahap1.py`, 6 test case): semua `OK`.

---

## Pembaruan Perbaikan Tahap 1 (Pasca Uji Lapangan Pertama)

Berdasarkan hasil pengujian di alat nyata:
1. LDR terbaca gelap padahal ruangan terang.
2. PIR aktif dan kondisi gelap, tetapi flash tidak menyala dan foto tidak terkirim.
3. Flash hanya menyala singkat (~1 detik) saat orang terdeteksi.

### H. `sketch_dec10a/sketch_dec10a.ino`

#### 18. Perbaikan Polaritas LDR (`KONDISI_GELAP LOW`), Abaikan LDR Saat Flash Nyala, & Durasi Minimal 10s / Perpanjang PIR+YOLO / Maks 30s
- **Bagian:** `KONDISI_GELAP`, `FLASH_MIN_ON_MS`, `FLASH_YOLO_HOLD_MS`, `FLASH_LDR_SETTLE_MS`, `lastAmbientLdrGelap`, `flashAutoSessionActive`, `flashReason`, `updateFlashControl()`, `flash_handler()`, `status_handler()`
- **Sebelum:**
  - `#define KONDISI_GELAP HIGH`, sehingga modul LDR yang mengeluarkan `HIGH` saat terang dan `LOW` saat gelap terbaca terbalik (ruangan terang dianggap gelap, ruangan gelap dianggap terang sehingga flash gagal menyala saat gelap).
  - Flash langsung mati `2 detik` setelah `PIR_PIN` turun ke `LOW`, tanpa batas minimal `10 detik` dan tanpa perpanjangan saat orang masih terlihat YOLO.
  - `/status` membaca pin LDR langsung meski flash sedang menyala (berisiko berubah jadi terang akibat pantulan flash).
- **Sesudah:**
  - **`#define KONDISI_GELAP LOW`** agar sesuai dengan polaritas modul LDR (`LOW` = gelap, `HIGH` = terang).
  - **Abaikan LDR selama flash menyala:** Selama `flashState == true` (ditambah jeda `FLASH_LDR_SETTLE_MS = 1000 ms` setelah flash mati), pembacaan LDR diabaikan dan `lastAmbientLdrGelap` dipertahankan di `/status` agar cahaya flash tidak memicu pembacaan terang sendiri.
  - **Aturan tunggal auto-flash (`FLASH_AUTO`):**
    - Flash langsung menyala saat **PIR aktif (`pirRaw`) DAN gelap (`ldrGelap`)** tanpa menunggu YOLO.
    - Bertahan **minimal 10 detik** (`FLASH_MIN_ON_MS = 10000`).
    - Setelah 10 detik, **diperpanjang** selama PIR masih aktif (`FLASH_PIR_OFF_DELAY_MS = 2000`) **atau** orang masih terlihat oleh YOLO lewat sinyal `GET /flash?state=extend` (`FLASH_YOLO_HOLD_MS = 2000`).
    - **Maksimal 30 detik** (`FLASH_MAX_ON_MS = 30000`), lalu mati dan terkunci (`MAX_30S_LOCKOUT`) sampai PIR sempat `LOW` lalu aktif ulang (`HIGH`).
  - **Pemisahan sesi (`flashAutoSessionActive`) & alasan (`flash_reason`):** Pulse `/foto` (`state=pulse`) dan transisi manual tidak memicu penahanan 10 detik saat selesai, sehingga tidak bentrok dengan auto-flash. Endpoint `/status` menambahkan `flash_reason`.
- **Alasan:** Menyelaraskan pembacaan LDR, memastikan flash menyala cukup lama (10–30 detik) tanpa mati mendadak oleh pantulan cahaya sendiri, dan menghapus bentrok antar mode flash.

---

### I. `monitor_yolo_pir.py`

#### 19. Perpanjangan Flash Orang Terlihat (`extend`), Jaminan Frame >= 0,7 Detik, & Log Berjam Lengkap
- **Bagian:** `log_sistem()`, `FLASH_EXTEND_INTERVAL_S`, `FlashWarmupTracker.evaluate()`, `atur_flash_mode()`, `ambil_frame_untuk_foto()`, `loop_polling_sensor()`, `main()`, `kirim_pesan_telegram()`, `kirim_foto_telegram()`
- **Sebelum:**
  - `FlashWarmupTracker` hanya mengecek waktu sejak flash menyala (`now`), belum memverifikasi apakah `frame_ts` dari frame yang dianalisis benar-benar diambil >= 0,7 detik setelah flash menyala.
  - Tidak ada pengiriman sinyal `extend` ke ESP32 saat orang masih terlihat di atas 10 detik.
  - Log terminal belum seragam memakai timestamp jam (`[HH:MM:SS]`), serta belum mencatat perubahan LDR, flash nyala/mati beserta alasannya, dan hasil YOLO secara terstruktur.
- **Sesudah:**
  - **Perpanjangan otomatis saat orang terlihat:** Saat `flash_on == True` dalam mode `auto` dan `person_valid == True`, `main()` mengirim `GET /flash?state=extend` setiap `1,0 detik` (tidak pernah menyalakan flash sendiri dan tidak melewati batas 30 detik ESP32).
  - **Jaminan foto/analisis >= 0,7 detik setelah flash menyala:** `FlashWarmupTracker.evaluate(..., frame_ts=frame_ts)` memastikan waktu tangkap frame (`frame_ts - flash_on_ts >= 0.7s`). Pada `/foto`, jika flash baru saja menyala (< 0,7s), sistem ikut menunggu hingga stabil sebelum mengambil frame.
  - **Log berjam (`[HH:MM:SS]`):** Seluruh perubahan **PIR**, **LDR**, **Flash** (nyala/mati + durasi + `flash_reason`), hasil **YOLO** (termasuk status jeda & jumlah/ID orang), **Buzzer**, dan status kirim **Telegram** (`Mengirim...`, `BERHASIL`, `GAGAL`) dicatat berjam melalui `log_sistem()`.
- **Alasan:** Memberi visibilitas penuh saat pengujian di alat nyata dan memastikan foto maupun analisis YOLO selalu menggunakan frame yang sudah diterangi flash minimal 0,7 detik.

### Status Verifikasi Perbaikan Tahap 1 (Lokal, Menunggu Uji Alat Nyata)
- Kompilasi ESP32-CAM (`sketch_dec10a/sketch_dec10a.ino`, `esp32:esp32:esp32cam`, core `3.3.11`): lolos tanpa error (`1024489 bytes` / `32%` program storage, `57488 bytes` / `17%` dynamic memory).
- Sintaks Python (`python -m py_compile monitor_yolo_pir.py`): lolos.
- Unit test Python (`test_tahap1.py`, **7 test case** termasuk pengecekan `frame_ts >= flash_on_ts + 0.7s` dan `atur_flash_mode("extend")`): semua `OK`.

---

## Pembaruan Berurutan: Bagian A (Filter Kendaraan), Bagian B (Flash Tanpa LDR), dan Bagian C (Fitur Baru Telegram/Python)

### Bagian A: Penanganan Kendaraan Terdeteksi sebagai Orang

#### 20. Deteksi Kendaraan + `agnostic_nms=True`, Tombol Frame Uji `[u]`, dan Benchmark `yolov8n` vs `yolov8s` / `yolov8n-pose`
- **File & Bagian:** `monitor_yolo_pir.py` (`TRACK_CLASSES`, `VEHICLE_CLASS_LABELS`, `pisahkan_deteksi_kelas()`, `filter_deteksi_pose()`, `simpan_frame_uji()`, tombol `[u]`, opsi `--pose`), serta file baru `benchmark_kendaraan.py`
- **Sebelum:** `model.track()` hanya memfilter `classes=[0]` (`person`) tanpa `agnostic_nms=True`, sehingga motor/sepeda/mobil tidak ikut bersaing pada NMS dan berisiko dilabeli `person`. Belum ada tombol simpan frame uji mentah maupun skrip benchmark kendaraan.
- **Sesudah:**
  - `model.track()` sekarang mendeteksi `TRACK_CLASSES = [0, 1, 2, 3, 5, 7]` (`person`, `bicycle`, `car`, `motorcycle`, `bus`, `truck`) dengan `agnostic_nms=True`.
  - `pisahkan_deteksi_kelas()` memastikan **hanya `person` (`cls=0`)** yang masuk ke `PersonValidator`, `SecurityCoordinator`, buzzer, maupun notifikasi Telegram; kendaraan hanya digambar kotak biru informatif di jendela monitor.
  - Tombol `[u]` di jendela monitor menyimpan frame mentah (tanpa kotak/HUD) ke folder `frame_uji/`.
  - Ditambahkan dukungan opsional `yolov8n-pose.pt` (`--pose` atau `USE_POSE_FILTER=true`) yang mensyaratkan minimal `POSE_MIN_KEYPOINTS = 5` titik tubuh dengan confidence `>= 0.40`.
  - Ditambahkan skrip `benchmark_kendaraan.py` untuk membandingkan `yolov8n.pt` dan `yolov8s.pt` (serta `--include-pose`) pada `conf` `0.45`–`0.75` secara nyata terhadap frame uji.
- **Catatan Frame Uji:** Folder `frame_uji/` belum berisi foto uji (`motor parkir`, `orang berjalan`, `pengendara motor`) sehingga pemilihan model/confidence final menunggu Anda mengambil frame uji via `[u]` dan menjalankan `python benchmark_kendaraan.py` (tanpa menebak angka).
- **Cara Mengetesnya:** Jalankan `monitor_yolo_pir.py`, arahkan ke motor parkir/orang/pengendara, tekan `[u]` untuk menyimpan minimal 3 frame uji ke `frame_uji/`, lalu jalankan `python benchmark_kendaraan.py` (dan `--include-pose` bila motor masih lolos).

---

### Bagian B: Flash Tanpa LDR (Siklus PIR -> Flash -> 0,7s -> YOLO Maks 3s -> Foto -> Mati)

#### 21. Penghapusan Seluruh Logika LDR & Penyatuan Siklus Flash di ESP32 + Python
- **File & Bagian:**
  - `sketch_dec10a/sketch_dec10a.ino`: hapus `LDR_PIN`, `KONDISI_GELAP`, `lastLdrLogged`, `lastAmbientLdrGelap`, dan `"ldr_gelap"` di `/status`; endpoint `/flash` kini mendukung `auto_on` (batas keamanan 10s), `auto_off`, `pulse`, `pulse_end`, `on`, `off`, `auto` dengan PWM soft-start anti-restart (`FLASH_PWM_MAX = 160`).
  - `monitor_yolo_pir.py`: `PirFlashYoloController`, `SecurityCoordinator` (dengan `photo_alerted`), `ambil_frame_untuk_foto()`, `buat_teks_status()`, `buat_teks_bantuan()`, HUD OpenCV.
- **Sebelum:** Flash masih bergantung pada pembacaan LDR gelap/terang, menyala minimal 10–30 detik di ESP32, dan `/foto` hanya menyalakan flash saat LDR terbaca gelap.
- **Sesudah:**
  - Seluruh logika & tampilan gelap/terang (`LDR`) dihapus dari ESP32, Python, dan Telegram (`/status` & caption foto).
  - Pada mode `PIR + YOLO`, `PirFlashYoloController` menjalankan siklus tunggal: **PIR aktif -> flash `auto_on` -> tunggu kamera stabil ~`0,7` detik -> YOLO memeriksa maksimal `3,0` detik -> jika ada orang, ambil foto + bunyi buzzer -> flash `auto_off`** (jika 3 detik habis tanpa orang, flash langsung mati).
  - **Anti-ulang orang sama:** Jika orang terdeteksi, flash tidak dinyalakan ulang selama orang yang sama masih memicu PIR (`SAME_PERSON_COOLDOWN_S = 10.0`s tanpa jeda tenang), dan `SecurityCoordinator` menjaga buzzer (2x total 2 detik) serta notifikasi foto **hanya jika PIR + YOLO, sekali per orang**.
  - Perintah `/foto` selalu memakai pulsa flash sementara (~0,7 detik warmup) bila flash sedang mati.
- **Cara Mengetesnya:** Lihat rincian Tahap 1 (`1.1` s/d `1.5`) di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md).

---

### Bagian C: Fitur Baru (Telegram & Python)

#### 22. Perintah `/aktif`, `/nonaktif`, `/jadwal`, Notifikasi Putus > 30s, Riwayat SQLite (`/riwayat`, `/rekap`, Rekap 21:00), & Tombol `"Alarm palsu"`
- **Bagian:** `SystemSettingsManager`, `parse_jadwal_str()`, `waktu_dalam_jadwal()`, `ConnectionMonitor`, `HistoryDatabase`, `cek_rekap_harian_otomatis()`, `tangani_perintah_telegram()`, `tangani_callback_telegram()`, `TELEGRAM_KEYBOARD`, `TELEGRAM_COMMANDS`, `.gitignore`
- **Fitur yang Ditambahkan:**
  1. **Kontrol Aktif & Jadwal Persisten (`pengaturan_sistem.json`):**
     - `/aktif`, `/nonaktif`, dan `/jadwal HH:MM-HH:MM` (mendukung rentang lewat tengah malam, mis. `22:00-06:00`, serta `/jadwal off` untuk menghapus).
     - Saat nonaktif atau di luar jadwal: tidak ada flash, buzzer, maupun notifikasi otomatis, sedangkan seluruh perintah manual (`/foto`, `/status`, `/flash_*`, `/buzzer`, `/riwayat`, `/rekap`, `/bantuan`) tetap bekerja.
  2. **Pemantau Koneksi (`ConnectionMonitor`):**
     - Mengirim 1 notifikasi Telegram bila ESP32 atau kamera terputus **> 30 detik**, dan 1 notifikasi pemulihan saat kembali tersambung.
  3. **Riwayat & Rekap SQLite (`riwayat_keamanan.db`):**
     - Menyimpan waktu, jumlah orang, confidence (`max` & `avg`), path foto ber-kotak (`foto_riwayat/..._boxed.jpg`), dan foto asli tanpa kotak (`foto_riwayat/..._raw.jpg`).
     - Perintah `/riwayat [jumlah]` dan `/rekap [YYYY-MM-DD]`, serta pengiriman rekap harian otomatis pukul **21:00** (tersimpan di `last_auto_recap_date` agar sekali sehari).
  4. **Tombol `"Alarm palsu"` Inline di Bawah Foto Telegram:**
     - Setiap foto peringatan memiliki tombol inline `Alarm palsu` (`callback_data="false_alarm:<id>"`). Saat diklik pemilik, kejadian ditandai `false_alarm = 1` di SQLite, foto asli **tanpa kotak** disalin ke folder `evaluasi_alarm_palsu/`, dan caption foto Telegram diperbarui.
  5. **Menu & Bantuan Diperbarui:** `/aktif`, `/nonaktif`, `/jadwal`, `/riwayat`, dan `/rekap` sudah dimasukkan ke `/bantuan`, `TELEGRAM_COMMANDS` (`setMyCommands`), dan `TELEGRAM_KEYBOARD`.
- **Cara Mengetesnya:** Lihat rincian Tahap 2 (`2.3` s/d `2.6`) di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md).

---

### Status Verifikasi Keseluruhan (A, B, C)

- **Sudah Diuji (Lokal / Simulasi di Lingkungan Ini):**
  - Kompilasi firmware Tahap B (`sketch_dec10a/sketch_dec10a.ino`, `esp32:esp32:esp32cam`, core `3.3.11`) via `arduino-cli`: lolos tanpa error (`1023117 bytes` / `32%` program storage, `57472 bytes` / `17%` dynamic memory).
  - Cek sintaks Python (`python -m py_compile monitor_yolo_pir.py benchmark_kendaraan.py`): lolos.
  - Simulasi & unit test Python (**14 test case**, semua lolos `OK`):
    - `test_tahapA.py` (**4 test case**): `TRACK_CLASSES`, pemisahan kelas kendaraan vs `person`, filter keypoint `yolov8n-pose`, penyimpanan frame uji JPG.
    - `test_tahapB.py` (**5 test case**): penghapusan LDR dari state/teks, siklus `PIR -> flash 0,7s -> YOLO maks 3s -> foto -> mati` & supresi orang sama `<10s`, timeout `3s` tanpa orang, `/foto` memakai flash, serta buzzer & notif hanya `PIR+YOLO` sekali per orang.
    - `test_tahapC.py` (**5 test case**): `/aktif`, `/nonaktif`, `/jadwal` siang & lewat tengah malam + persistensi JSON, `ConnectionMonitor` putus >30s & pulih sekali per kejadian, SQLite `/riwayat` + `/rekap` + rekap otomatis 21:00 + callback `Alarm palsu` menyalin foto tanpa kotak, serta kelengkapan `/bantuan`.
  - Eksekusi `python benchmark_kendaraan.py` saat `frame_uji/` kosong: berjalan bersih dan meminta pengambilan frame uji via tombol `[u]`.
- **Harus Diuji Anda di Alat Nyata:**
  1. Upload ulang [sketch_dec10a.ino](file:///F:/pnm/smt3/IOT/projek/sketch_dec10a/sketch_dec10a.ino) ke ESP32-CAM dan pastikan ESP32 tidak restart saat flash menyala.
  2. Jalankan `python monitor_yolo_pir.py` dan ambil minimal 3 frame uji lewat tombol `[u]` (motor parkir, orang berjalan, pengendara motor), lalu jalankan `python benchmark_kendaraan.py` (dan `--include-pose` bila motor masih lolos) untuk menentukan model (`yolov8n.pt` vs `yolov8s.pt` / `yolov8n-pose.pt`) dan `conf` final berdasarkan angka & FPS nyata.
  3. Uji fisik siklus flash tanpa LDR (`PIR -> flash -> 0,7s -> YOLO maks 3s -> foto -> mati`), `/foto` memakai flash, dan tidak ada flash/buzzer/notif ulang untuk orang sama.
  4. Uji Telegram langsung: `/aktif`, `/nonaktif`, `/jadwal`, putus ESP32/kamera > 30 detik lalu sambung lagi, `/riwayat`, `/rekap`, rekap jam `21:00`, dan klik tombol `Alarm palsu` di bawah foto Telegram.

---

## Pembaruan Alur Analisis Kontinu & Validasi `yolov8n-pose.pt` (Perbaikan Macet & Motor Terbaca Orang)

### J. `monitor_yolo_pir.py`

#### 23. Hapus Kunci Global (`MENUNGGU ORANG SAMA SELESAI`), Alur Tunggal `yolov8n-pose.pt`, & Status Per ID (`CALON -> VALID -> SUDAH DILAPORKAN`)
- **Bagian:** `POSE_MODEL_PATH`, `POSE_KEYPOINT_CONF`, `POSE_MIN_KEYPOINTS`, `MOVEMENT_MIN_PX`, `MOVEMENT_DIAG_RATIO`, `PIR_TOLERANCE_S`, `evaluasi_pose_manusia()`, `TrackedPerson`, `PersonIdentityManager`, `PosePersonAnalyzer`, `PirFlashCooldownController`, `gambar_kotak_analisis()`, `gambar_hud_monitor()`, `dispatch_alert_event()`, `main()`
- **Penyebab Masalah Sebelumnya:**
  - `PirFlashYoloController` menggunakan kunci global `same_person_suppressed`: setelah 1 kotak (bahkan motor parkir) terdeteksi, YOLO berhenti total dengan status `MENUNGGU ORANG SAMA SELESAI` dan terus memperpanjang timer setiap kali PIR masih `HIGH` (`PIR_HOLD_MS = 4000` ms + cooldown `10s`), sehingga orang kedua maupun sistem keseluruhan macet.
  - Deteksi lama memakai `yolov8n.pt` (boks saja), sehingga motor parkir di frame `123437` / `123517` masih terdeteksi sebagai `"Orang"` (`68%`–`78%`).
- **Sesudah:**
  - **Satu alur analisis & tracking kontinu tanpa kunci global:** `PirFlashYoloController` dan jalur `yolov8n.pt` (`pisahkan_deteksi_kelas`) dihapus total. Kini **hanya `yolov8n-pose.pt`** yang berjalan terus di kedua mode (`PIR + YOLO` dan `YOLO ONLY`); bedanya hanya `PIR + YOLO` mensyaratkan PIR aktif dalam **5 detik terakhir** (`PIR_TOLERANCE_S = 5.0`), sedangkan `YOLO ONLY` tidak.
  - **Validasi titik tubuh `yolov8n-pose.pt` (`evaluasi_pose_manusia()`):**
    - Titik dihitung terlihat jika confidence titik `>= 0.50` (`POSE_KEYPOINT_CONF = 0.50`).
    - Wajib minimal **2 bahu atau 1 bahu + 1 pinggul**, ditambah minimal **5 titik total** (`POSE_MIN_KEYPOINTS = 5`).
    - Susunan anatomi wajar: rata-rata `y` kepala <= bahu (+ toleransi `0.08 * tinggi_kotak`) dan bahu <= pinggul (+ toleransi `0.05 * tinggi_kotak`) agar tetap lolos untuk orang duduk/membungkuk.
  - **Syarat pernah bergerak & status per ID (`CALON -> VALID -> SUDAH DILAPORKAN`):**
    - Setiap ID logis (`< 10 detik` hilang atau ganti nomor di posisi hampir sama tetap dianggap ID sama oleh `PersonIdentityManager`) dinilai terpisah:
    - `CALON` menjadi `VALID` hanya jika lolos pose **3 dari 5 frame**, syarat titik tubuh terpenuhi, dan **pernah bergerak** (perpindahan EMA pusat kotak atau centroid tubuh atas `>= max(16 px, 6% diagonal)` agar getaran kotak benda diam tidak lolos). Setelah `VALID`, tetap `VALID` walau orang duduk diam.
    - Kotak `CALON` / gagal tampil **abu-abu** disertai alasan (mis. `CALON: belum bergerak`, `CALON: pose kurang (...)`) dan tidak pernah memicu buzzer, flash, foto, atau riwayat SQLite.
    - Setiap orang baru yang `VALID` (terpenuhi syarat mode) langsung memicu buzzer, flash foto, penyimpanan, dan Telegram sekali (`SUDAH DILAPORKAN`), walaupun orang lain sudah ada; beberapa orang baru bersamaan digabung menjadi **satu** peringatan.
  - **Flash ruangan gelap berbasis PIR (`PirFlashCooldownController`):** Saat PIR baru aktif (rising edge), flash dinyalakan sebentar (`2,8 detik`) agar YOLO bisa melihat, dengan jeda minimal **10 detik** (`FLASH_PIR_COOLDOWN_S = 10.0`) antar flash PIR.
  - **Pemisahan lapisan:** `PosePersonAnalyzer` murni melakukan analisis dan menghasilkan `AnalysisResult` / `DetectionAlertEvent`; `dispatch_alert_event()` menangani buzzer, flash foto, SQLite, dan Telegram (siap dihubungkan ke Firebase di tahap berikutnya); `gambar_kotak_analisis()` & `gambar_hud_monitor()` menangani tampilan.
- **Cara Mengetesnya:** Lihat rincian Tahap 1 (`1.1`–`1.5`) dan Tahap 2 (`2.1`–`2.2`) di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md).

### Hasil Uji `yolov8n-pose.pt` pada Frame Nyata (`foto_riwayat/`, `conf=0.45`, `kpt_conf>=0.50`)

| Frame Uji | Waktu / FPS | Kotak Terdeteksi | Total Titik >= 0.50 | Bahu / Pinggul | Posisi Y (Kepala / Bahu / Pinggul) | Hasil Pose |
|---|---|---:|---:|---|---|---|
| `motor_parkir_1 (123437)` | 62.2 ms (16.1 FPS) | 0 | - | - | - | Tidak terdeteksi (aman) |
| `motor_parkir_2 (123517)` | 57.6 ms (17.4 FPS) | 0 | - | - | - | Tidak terdeteksi (aman) |
| `orang_berdiri_1 (122754)` | 56.6 ms (17.7 FPS) | 1 (`0.90`) | 17 | 2 / 2 | `141.2 / 181.3 / 278.1` | `pose_ok=True` |
| `orang_berdiri_2 (122815)` | 56.0 ms (17.9 FPS) | 1 (`0.87`) | 17 | 2 / 2 | `112.5 / 160.9 / 281.9` | `pose_ok=True` |
| `orang_duduk_hijab (121433)` | 55.8 ms (17.9 FPS) | Kotak #0 (`0.66`, lengan pinggir) | 3 | 1 / 0 | `None / 242.8 / None` | `pose_ok=False` (ditolak) |
| `orang_duduk_hijab (121433)` | 55.8 ms (17.9 FPS) | Kotak #1 (`0.62`, orang duduk) | 10 | 2 / 0 | `175.9 / 255.4 / None` | `pose_ok=True` |
| `orang_setengah_badan_1 (121321)` | 55.5 ms (18.0 FPS) | Kotak #0 (`0.84`, setengah badan) | 8 | 2 / 0 | `173.2 / 284.4 / None` | `pose_ok=True` |
| `orang_setengah_badan_1 (121321)` | 55.5 ms (18.0 FPS) | Kotak #1 (`0.67`, lengan pinggir) | 3 | 1 / 0 | `None / 268.8 / None` | `pose_ok=False` (ditolak) |
| `orang_setengah_badan_2 (123629)` | 56.8 ms (17.6 FPS) | Kotak #0 (`0.80`, pinggang ke bawah) | 6 | 0 / 2 | `None / None / 169.0` | `pose_ok=False` (`b=0, p=2`) |
| `pengendara_motor (123542)` | 56.1 ms (17.8 FPS) | 1 (`0.92`, pengendara) | 16 | 2 / 2 | `170.7 / 194.0 / 256.3` | `pose_ok=True` (motor aman) |

- **Rata-rata kecepatan `yolov8n-pose.pt` (CPU, `imgsz=640`):** **57.1 ms (~17.5 FPS)**.
- **Simulasi alur lengkap (`test_pose_dan_alur.py` 6 test case & `test_tahapC.py` 5 test case):** seluruh 11 test case lolos `OK` (ruangan berisi barang/getaran kotak, 1 orang, orang ke-2 masuk saat orang ke-1 masih ada, 2 orang baru digabung, orang duduk diam, dan flash PIR ruangan gelap jeda 10s).
- **Status di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md):** ditandai `[~]` menunggu hasil uji langsung di alat nyata.

---

## Pembaruan Tahap 3A: Sinkronisasi Python ke Firebase Firestore

> **Catatan Keamanan:** Isi `serviceAccountKey.json` dan kredensial Firebase tidak pernah ditulis di dokumen maupun di-commit; seluruh file kunci dikecualikan lewat `.gitignore`.

### K. `.gitignore` dan `.env.example`

#### 24. Pengecualian File Kunci Firebase & Flutter
- **Bagian:** [.gitignore](file:///F:/pnm/smt3/IOT/projek/.gitignore), [.env.example](file:///F:/pnm/smt3/IOT/projek/.env.example)
- **Sesudah:**
  - `.gitignore` menambahkan pengecualian untuk `serviceAccountKey.json`, `*firebase-adminsdk*.json`, `google-services.json`, `**/google-services.json`, `firebase_options.dart`, `**/firebase_options.dart`, `*.jks`, `*.keystore`, dan `key.properties` sebelum implementasi kode Firebase dimulai.
  - `.env.example` menambahkan contoh konfigurasi opsional `FIREBASE_ENABLED=true` dan `FIREBASE_CRED_PATH=serviceAccountKey.json`.

### L. `firebase_sync.py` dan Integrasi `monitor_yolo_pir.py`

#### 25. Modul Sinkronisasi Firestore (`FirebaseSyncManager`) & Eksekusi Perintah Bersama
- **File & Bagian:** [firebase_sync.py](file:///F:/pnm/smt3/IOT/projek/firebase_sync.py), [monitor_yolo_pir.py](file:///F:/pnm/smt3/IOT/projek/monitor_yolo_pir.py) (`kumpulkan_status_firebase()`, `eksekusi_aksi_perintah()`, `tangani_perintah_telegram()`, `tangani_callback_telegram()`, `dispatch_alert_event()`, `main()`)
- **Library Baru:** `firebase-admin` (`7.8.0`, diinstal lewat `pip install firebase-admin`).
- **Fitur yang Diimplementasikan:**
  - **Status Real-Time & Heartbeat Hemat Kuota (`sistem/status`):**
    - Mengirim status (`python_online`, `esp32_online`, `video_mode`, `pir`, `orang_terdeteksi`, `jumlah_orang`, `flash`, `flash_mode`, `mode_deteksi`, `sistem_aktif`, `otomatis_aktif`, `jadwal`, `status_oto_ket`) hanya ketika ada field pemicu berubah dengan jeda minimal **3 detik** (`STATUS_MIN_INTERVAL_S = 3.0`), plus tanda hidup (heartbeat) setiap **30 detik** (`HEARTBEAT_INTERVAL_S = 30.0`).
    - Perubahan `rssi` dan `uptime_ms` saja **tidak** memicu tulis (ikut terbawa saat perubahan status lain atau heartbeat 30 detik).
  - **Riwayat Kejadian & Thumbnail <= 50 KB (`riwayat_kejadian/{event_id}`):**
    - Setiap deteksi orang valid diunggah secara asinkron (non-blocking) ke Firestore berisi `timestamp`, `person_count`, `max_confidence`, `avg_confidence`, `mode`, `logical_ids`, `false_alarm`, serta `thumbnail_base64` hasil kompresi bertahap (`kompres_thumbnail_base64()`) dengan target **<= 50 KB** (tanpa Firebase Storage).
    - Status `Alarm palsu` disinkronkan dua arah antara SQLite/Telegram dan Firestore (`enqueue_false_alarm_update()`).
  - **Antrean Perintah Berbasis Transaksi & Server Timestamp (`perintah_kontrol/{id}`):**
    - Perintah dari aplikasi diklaim lewat transaksi Firestore (`klaim_perintah_transaksi()`) sehingga **hanya dijalankan sekali** (`pending` -> `processing` -> `success` / `failed`).
    - Umur perintah dihitung dari **server timestamp Firestore** (`created_at` vs `read_time`), bukan jam HP/klien; perintah lebih lama dari **30 detik** otomatis ditandai `expired` dan diabaikan.
    - Eksekusi perintah memanggil fungsi bersama `eksekusi_aksi_perintah()` yang juga dipakai oleh Telegram (`/foto`, `/flash_on`, `/flash_off`, `/flash_auto`, `/buzzer`, `/mode`, `/aktif`, `/nonaktif`, `/jadwal`, serta `false_alarm`), tanpa mengubah logika analisis, buzzer, flash, maupun Telegram.
  - **Tahan Internet Putus:** Seluruh operasi Firestore berjalan di thread background dengan penanganan error spesifik sehingga deteksi YOLO, buzzer, dan penyimpanan SQLite lokal tetap berjalan normal saat internet terputus.
- **Status Verifikasi Tahap 3A:**
  - `python -m py_compile firebase_sync.py monitor_yolo_pir.py` -> lolos.
  - Unit test lokal (`test_firebase_sync.py`, **5 test case**): lolos semua (`OK`) dalam `0.082s` (uji filter trigger vs RSSI/uptime & batas 3s/30s, kompresi thumbnail <= 50 KB pada frame acak 640x480, transaksi klaim sekali + kedaluwarsa server timestamp > 30s, ketahanan saat Firestore offline, dan eksekusi perintah bersama dengan Telegram).
  - Checklist `3.1` di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md) ditandai `[~]` menunggu uji langsung dengan Firestore Console & alat nyata.
- **Hasil Uji Lapangan Pemilik (Tahap 3A):**
  - `sistem/status` dan `riwayat_kejadian` terverifikasi masuk ke Firestore; `3.1` tetap `[~]` karena pengujian internet putus dan sinkronisasi alarm palsu dua arah belum dijalankan.

---

## Pembaruan Tahap 3B: Aplikasi Flutter `app_keamanan` (Login & Halaman Beranda)

### M. `app_keamanan/` (Android, package `com.keamanan.app_keamanan`)

#### 26. Proyek Flutter, Integrasi Auth + Firestore, Halaman Login, dan Halaman Beranda
- **File & Bagian:**
  - [pubspec.yaml](file:///F:/pnm/smt3/IOT/projek/app_keamanan/pubspec.yaml): menambahkan `firebase_core` (`^5.2.0`), `firebase_auth` (`^7.1.0`), dan `cloud_firestore` (`^7.2.0`).
  - [build.gradle.kts](file:///F:/pnm/smt3/IOT/projek/app_keamanan/android/app/build.gradle.kts) & [AndroidManifest.xml](file:///F:/pnm/smt3/IOT/projek/app_keamanan/android/app/src/main/AndroidManifest.xml): `applicationId = "com.keamanan.app_keamanan"`, `minSdk = maxOf(flutter.minSdkVersion, 23)`, izin `INTERNET`, dan label `"Keamanan Ruangan"`.
  - [main.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/lib/main.dart), [firebase_options.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/lib/firebase_options.dart) *(placeholder sebelum `flutterfire configure`)*, [system_status.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/lib/models/system_status.dart), [login_screen.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/lib/screens/login_screen.dart), [home_screen.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/lib/screens/home_screen.dart), dan [widget_test.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/test/widget_test.dart).
  - [.gitignore](file:///F:/pnm/smt3/IOT/projek/.gitignore): mengecualikan artefak build Flutter/Android (`app_keamanan/.dart_tool/`, `app_keamanan/build/`, `app_keamanan/android/.gradle/`, `app_keamanan/android/local.properties`, dll.).
- **Fitur yang Diimplementasikan:**
  - **Login Pemilik (`LoginScreen`):** Validasi form email/password, toggle tampilkan sandi, penanganan error `FirebaseAuthException` berbahasa Indonesia, dan perutean otomatis via `FirebaseAuth.instance.authStateChanges()`.
  - **Beranda (`HomeScreen`):** Stream real-time ke dokumen Firestore `sistem/status` menampilkan status **Sistem ONLINE/OFFLINE** (otomatis dianggap offline bila `last_heartbeat_ms > 70 detik`, dievaluasi ulang tiap 5 detik), status **ESP32 Online/Offline**, RSSI, uptime, video mode, kartu **PIR**, **Deteksi Orang**, **LED Flash + Mode**, **Mode Deteksi**, status **Pemantauan Otomatis + Jadwal**, serta tombol **Keluar (Logout)**.
- **Status Verifikasi Tahap 3B:**
  - `flutter analyze` -> `No issues found!`.
  - `flutter test` ([widget_test.dart](file:///F:/pnm/smt3/IOT/projek/app_keamanan/test/widget_test.dart), **3 test case**): seluruh 3 test lulus (`All tests passed!`).
  - Checklist `3.2` di [ATURAN.md](file:///F:/pnm/smt3/IOT/projek/ATURAN.md) tetap `[ ]` sampai tahap tombol kontrol dan riwayat selesai.


---

## Pembaruan Tahap 3C: Perintah Gaya Telegram, Riwayat & Alarm Palsu di Flutter, serta Mode Headless Python

### N. `monitor_yolo_pir.py`, `firebase_sync.py`, dan `.env.example`

#### 27. Dukungan Penuh Seluruh Perintah Telegram via Firestore + Lampiran Foto `/foto` + Mode `--headless`
- **File & Bagian:** [monitor_yolo_pir.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/monitor_yolo_pir.py) (`eksekusi_aksi_perintah()`, `get_esp32_base_url()`, `get_esp32_stream_url()`, `parse_args()`, `main()`), [firebase_sync.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/firebase_sync.py) (`_encode_and_publish_manual_photo()`, `proses_perintah_doc()`), [.env.example](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/.env.example)
- **Sesudah:**
  - `eksekusi_aksi_perintah()` kini mendukung seluruh perintah Telegram termasuk `/status` (memanggil `ambil_status_esp32()` lalu membalas teks status lengkap), `/riwayat [jumlah]`, `/rekap [YYYY-MM-DD]`, dan `/bantuan` (melengkapi `/foto`, `/flash_on`, `/flash_off`, `/flash_auto`, `/aktif`, `/nonaktif`, `/jadwal`, `/buzzer`, `/mode`, dan `/false_alarm`).
  - Saat perintah `/foto` dieksekusi dari aplikasi, `firebase_sync.py` menyimpan thumbnail <= 50 KB Base64 ke `sistem/foto_terbaru` sekaligus menyertakannya pada dokumen hasil `perintah_kontrol/{id}` (`thumbnail_base64`) agar tampil langsung di gelembung balasan chat aplikasi.
  - Ditambahkan opsi `--headless` (atau `HEADLESS=true` di `.env`) agar `monitor_yolo_pir.py` dapat berjalan 24/7 tanpa jendela GUI OpenCV di Raspberry Pi / Mini PC / VPS Linux, serta dukungan opsional `ESP32_BASE_URL` / `ESP32_STREAM_URL` untuk akses ESP32 lewat tunnel HTTPS.

### O. `app_keamanan/` (Tab Perintah Gaya Telegram & Tab Riwayat)

#### 28. Konsol Perintah Bot Gaya Telegram (12 Tombol + Input + Foto Respon) & Riwayat Deteksi + Tombol `Alarm palsu`
- **File Baru & Diubah:**
  - [command_record.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/models/command_record.dart), [detection_event.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/models/detection_event.dart), [latest_photo.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/models/latest_photo.dart)
  - [iot_command_service.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/services/iot_command_service.dart)
  - [photo_viewer.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/widgets/photo_viewer.dart)
  - [command_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/command_screen.dart)
  - [history_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/history_screen.dart)
  - [home_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/home_screen.dart)
  - [widget_test.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/test/widget_test.dart)
- **Fitur yang Diimplementasikan:**
  - **Navigasi 3 Tab (`Beranda`, `Perintah`, `Riwayat`):** Beranda menampilkan status real-time, kontrol cepat IoT, dan preview foto manual terbaru (`sistem/foto_terbaru`).
  - **Tab `Perintah` (`CommandScreen`):** Antarmuka mirip chat bot Telegram dengan keyboard 3x4 permanen (`/foto`, `/status`, `/riwayat`, `/flash_on`, `/flash_off`, `/flash_auto`, `/aktif`, `/nonaktif`, `/rekap`, `/buzzer`, `/mode`, `/bantuan`), kolom ketik perintah bebas (mis. `/jadwal 22:00-06:00`), tombol dialog pengatur jadwal, status kesiapan Python/ESP32, serta gelembung respon real-time (termasuk foto `/foto` dengan zoom layar penuh).
  - **Tab `Riwayat` (`HistoryScreen`):** Menampilkan daftar kejadian dari `riwayat_kejadian` lengkap dengan foto (zoom), ID orang, waktu, confidence, mode, ringkasan valid/alarm palsu, serta tombol `Alarm palsu` yang mengirim `/false_alarm <event_id>` ke Python & menyelaraskan ke SQLite + Firestore.
  - Checklist `3.2` di [ATURAN.md](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/ATURAN.md) ditandai `[~]` menunggu pengujian langsung pada alat nyata.


---

## Pembaruan Deployment Cloud VPS (Cara B1: Docker, systemd, Cloudflare Tunnel, & Firestore Rules)

### P. File Deployment Server & Keamanan Firestore

#### 29. Paket Siap Deploy Cloud VPS + Dukungan `DATA_DIR` + `firestore.rules`
- **File Baru & Diubah:**
  - [requirements-server.txt](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/requirements-server.txt): dependency Python versi server (`torch`/`torchvision` CPU-only + `opencv-python-headless` + `ultralytics` + `firebase-admin`).
  - [Dockerfile](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/Dockerfile), [docker-compose.yml](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/docker-compose.yml), dan [.dockerignore](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/.dockerignore): containerisasi headless (`python monitor_yolo_pir.py --headless`) dengan mount read-only untuk `serviceAccountKey.json`, `env_file: .env`, dan volume persisten `./data:/app/data`.
  - [keamanan-iot.service](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/keamanan-iot.service): unit file `systemd` untuk menjalankan program 24/7 di VPS Ubuntu tanpa Docker.
  - [cloudflared-config.example.yml](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/cloudflared-config.example.yml) & [PANDUAN_VPS_B1.md](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/PANDUAN_VPS_B1.md): template Cloudflare Tunnel (Port 80 & Port 81 ESP32-CAM) serta panduan langkah demi langkah.
  - [firestore.rules](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/firestore.rules): aturan keamanan Firestore (terkunci ke UID pemilik, read-only klien untuk `sistem/*` & `riwayat_kejadian/*`, validasi skema ketat + allowlist 17 perintah + server timestamp untuk `create` di `perintah_kontrol/*`, serta default deny).
  - [monitor_yolo_pir.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/monitor_yolo_pir.py) & [.gitignore](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/.gitignore): dukungan opsional variabel lingkungan `DATA_DIR` agar database SQLite, pengaturan jadwal, dan folder foto bisa diarahkan ke volume persisten Docker (`/app/data`) tanpa mengubah perilaku lokal, serta mengecualikan `data/` dan `venv/` dari Git.


---

## Pembaruan Mode Cloud Push/Pull 100% Tanpa Perangkat Lokal (Cara B2)

### Q. `cloud_server.py`, `sketch_dec10a.ino`, dan Konfigurasi Cloud HTTPS

#### 30. Server Cloud Push/Pull (`cloud_server.py`) & Firmware Dual-Mode ESP32-CAM
- **File Baru & Diubah:**
  - [cloud_server.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/cloud_server.py): server FastAPI + Uvicorn yang menerima `POST /api/device/heartbeat` (dilindungi `X-Device-Key` via `hmac.compare_digest`, membalas antrean perintah berbasis baris/JSON) dan `POST /api/device/frame` (JPEG frame untuk analisis `yolov8n-pose.pt` dan respon `/foto`), terintegrasi penuh dengan `PosePersonAnalyzer`, `HistoryDatabase`, `SystemSettingsManager`, `FirebaseSyncManager`, dan Bot Telegram.
  - [sketch_dec10a.ino](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/sketch_dec10a/sketch_dec10a.ino): menambahkan task FreeRTOS `cloudSyncTask` (Core 0, non-blocking) menggunakan library bawaan `HTTPClient.h` dan `WiFiClientSecure.h` tanpa ketergantungan library eksternal. Aktif otomatis saat `cloudServerUrl` diisi, sambil **mempertahankan 100% server lokal Port 80/81** (`buildStatusJson()`, `triggerBuzzerPattern()`, `applyFlashStateCommand()` dipakai bersama).
  - [requirements-server.txt](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/requirements-server.txt), [Dockerfile](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/Dockerfile), [docker-compose.cloud.yml](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/docker-compose.cloud.yml), [Caddyfile](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/Caddyfile), [keamanan-cloud.service](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/keamanan-cloud.service), [.env.example](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/.env.example), dan [PANDUAN_VPS_B2.md](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/PANDUAN_VPS_B2.md).


---

## Pembaruan Dukungan Deploy Gratis Hugging Face Spaces (Docker SDK)

### R. `firebase_sync.py`, `cloud_server.py`, dan `deploy/hf_space/`

#### 31. Dukungan `FIREBASE_CRED_JSON` (Secrets) + Root Health Check `/` + Paket Hugging Face Spaces
- **File Baru & Diubah:**
  - [firebase_sync.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/firebase_sync.py): `FirebaseSyncManager.start()` kini mendukung inisialisasi kredensial Firebase langsung dari variabel lingkungan `FIREBASE_CRED_JSON` (JSON mentah maupun Base64) untuk platform cloud seperti Hugging Face Spaces Secrets, sambil tetap memakai `FIREBASE_CRED_PATH` (`serviceAccountKey.json`) sebagai fallback lokal/VPS.
  - [cloud_server.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/cloud_server.py): menambahkan endpoint `GET /` (alias `/health`) untuk health check bawaan Hugging Face Spaces serta fallback port `PORT` bila `CLOUD_PORT` tidak diset.
  - [Dockerfile](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/hf_space/Dockerfile), [README.md](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/hf_space/README.md), [PANDUAN_HUGGINGFACE.md](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/PANDUAN_HUGGINGFACE.md), dan [.env.example](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/.env.example): paket lengkap deploy gratis 2 vCPU / 16 GB RAM (non-root UID 1000, port `7860`) beserta panduan langkah demi langkah.


---

## Pembaruan Notebook Google Colab (Server Cloud Gratis Tanpa Credit Card)

### S. `deploy/Keamanan_IoT_Colab.ipynb`

#### 32. Notebook Google Colab Siap Pakai untuk Menjalankan `cloud_server.py` + Cloudflare Quick Tunnel
- **File Baru:** [Keamanan_IoT_Colab.ipynb](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/Keamanan_IoT_Colab.ipynb)
- **Fungsi:** Memungkinkan pemilik menjalankan `cloud_server.py` (YOLOv8-Pose + Firebase Firestore + Bot Telegram) secara gratis di Google Colab (12 GB RAM, tanpa credit card) dengan 4 sel berurutan yang otomatis membuka URL HTTPS `https://*.trycloudflare.com` untuk diisi ke `cloudServerUrl` di [sketch_dec10a.ino](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/sketch_dec10a/sketch_dec10a.ino).


---

## Pembaruan Tahap 5: Live Kamera Langsung di Aplikasi Flutter & Cloud Server

### T. `cloud_server.py`, `firebase_sync.py`, `deploy/Keamanan_IoT_Colab.ipynb`, & `app_keamanan/`

#### 33. Endpoint Live Kamera Ber-Kotak YOLO (`/api/live/frame` & `/api/live/stream`) + Tab `Live` di Aplikasi Flutter
- **File Baru & Diubah:**
  - [cloud_server.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/cloud_server.py): menyimpan frame hasil anotasi YOLO terbaru (`set_annotated_frame`), menyediakan `GET /api/live/frame` (JPEG) dan `GET /api/live/stream` (MJPEG browser) yang dilindungi token acak `LIVE_VIEW_TOKEN` (`X-Live-Token` / `?token=`), serta endpoint localhost-only `POST /api/internal/public-url` untuk menyinkronkan `live_url` dan `live_token` secara otomatis ke Firestore `sistem/status`.
  - [firebase_sync.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/firebase_sync.py): menambahkan `live_url` ke `STATUS_TRIGGER_KEYS` agar perubahan URL live langsung tersinkron.
  - [Keamanan_IoT_Colab.ipynb](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/Keamanan_IoT_Colab.ipynb): Sel 4 otomatis mendaftarkan URL `trycloudflare.com` ke `cloud_server.py` dan menampilkan link `Live Stream` browser.
  - [system_status.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/models/system_status.dart), [live_camera_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/live_camera_screen.dart), [home_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/home_screen.dart), dan [widget_test.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/test/widget_test.dart): menambahkan tab **`Live`** di aplikasi Flutter dengan pemutaran frame tanpa kedip (`gaplessPlayback: true`), tombol **Putar/Jeda**, toggle **Kotak YOLO**, zoom **Layar Penuh**, opsi **URL Manual** (untuk mode LAN lokal), dan tombol kontrol cepat (`/foto`, `/flash_*`, `/buzzer`, `/mode`).
  - Checklist `5.1` di [ATURAN.md](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/ATURAN.md) ditandai `[~]` menunggu uji alat nyata.


---

## Pembaruan Optimasi Kelancaran Live Kamera (Keep-Alive & Adaptive FPS)

### U. `sketch_dec10a.ino`, `cloud_server.py`, & `live_camera_screen.dart`

#### 34. Pengurangan Lag Live Kamera (HTTPS Keep-Alive ESP32 + Adaptive 120 ms Live Interval + Persistent HttpClient Flutter)
- **File Diubah:** [sketch_dec10a.ino](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/sketch_dec10a/sketch_dec10a.ino), [cloud_server.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/cloud_server.py), [live_camera_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/live_camera_screen.dart)
- **Penyebab Lag Sebelumnya:**
  - ESP32 membuka koneksi HTTPS TLS baru di setiap frame (`http.setReuse(false)` -> +600–1200 ms handshake per frame) dan interval default `900 ms` (~0,6–1 FPS).
  - Flutter juga membuat `HttpClient` baru tiap `550 ms` (ulang TLS handshake tiap frame).
- **Sesudah:**
  - **ESP32 (`cloudSyncTask`):** memakai satu koneksi `HTTPClient` + `WiFiClientSecure` persisten (`setReuse(true)` + `Connection: keep-alive`) dan batas bawah interval diturunkan ke `80 ms` (`vTaskDelay(15 ms)`).
  - **Cloud Server (`cloud_server.py`):** saat tab `Live` aplikasi dibuka (terdeteksi dari hit `/api/live/frame` dalam 6 detik terakhir), server otomatis memerintahkan ESP32 mempercepat upload ke `FRAME_INTERVAL_MS=120`, sekaligus meng-cache byte JPEG mentah & ber-kotak YOLO agar tidak encode ulang tiap request.
  - **Flutter (`LiveCameraScreen`):** memakai satu `HttpClient` persisten dengan `keep-alive` dan loop adaptif (jeda `80 ms` setelah frame sebelumnya selesai).


---

## Pembaruan Optimasi FPS Spontan Mode Cloud (HVGA + Interval 60 ms / 30 ms)

### V. `sketch_dec10a.ino`, `cloud_server.py`, `Keamanan_IoT_Colab.ipynb`, & `live_camera_screen.dart`

#### 35. Frame Ringan HVGA (480×320, Kualitas 16) + Interval Live 60 ms + Polling Flutter 30 ms
- **Sesudah:**
  - [sketch_dec10a.ino](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/sketch_dec10a/sketch_dec10a.ino): saat `cloudServerUrl` terisi (Mode Cloud B2), kamera otomatis memakai `FRAMESIZE_HVGA` (`480×320`) dengan `jpeg_quality = 16` (~10–14 KB/frame, upload 2–3× lebih cepat); mode lokal tetap `VGA` kualitas `12`. Batas bawah interval diturunkan ke `50 ms` (`vTaskDelay(10 ms)`).
  - [cloud_server.py](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/cloud_server.py): `CLOUD_FRAME_INTERVAL_LIVE_MS = 60`, `CLOUD_FRAME_INTERVAL_ACTIVE_MS = 180`, dan stream MJPEG `0.08s`.
  - [Keamanan_IoT_Colab.ipynb](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/deploy/Keamanan_IoT_Colab.ipynb): menetapkan `IMG_SZ=480` untuk inferensi lebih cepat.
  - [live_camera_screen.dart](file:///c:/Users/farid/.gemini/antigravity/scratch/UAS-IOT/app_keamanan/lib/screens/live_camera_screen.dart): jeda antar-frame adaptif dipercepat menjadi `30 ms`.
