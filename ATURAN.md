# Aturan Kerja dan Checklist Progres Proyek

Dokumen ini menjadi pedoman kerja dan daftar periksa kemajuan proyek **Sistem Keamanan Ruangan ESP32-CAM + YOLOv8 + PIR**.

---

## BAGIAN 1: ATURAN KERJA

1. **Berurutan, Satu Tahap Sekali Jalan**
   - Kerjakan checklist secara berurutan dari Tahap 1 hingga Tahap 6.
   - Selesaikan satu tahap terlebih dahulu dan tunggu hasil pengujian di alat nyata sebelum melangkah ke tahap berikutnya.
2. **Jangan Merusak Fitur yang Sudah Jalan**
   - Pertahankan seluruh fitur yang sudah berfungsi (stream MJPEG Port 81, fallback Snapshot Port 80, pembacaan sensor `/status`, kontrol buzzer `/buzzer`, bot Telegram + keyboard + validasi pemilik, filter 3 dari 5 frame, dan penolakan frame basi > 3 detik).
3. **Aturan Penandaan Status Checklist**
   - `[ ]` : Belum dikerjakan atau implementasi belum sesuai target.
   - `[~]` : Kode selesai dibuat dan sudah diverifikasi/disimulasikan secara lokal, tetapi **belum diuji di alat nyata**.
   - `[x]` : **Hanya boleh dicentang jika sudah diuji langsung di alat nyata oleh pemilik proyek dan dinyatakan berhasil.**
4. **Pencatatan dan Keamanan Dokumen**
   - Setiap perubahan kode atau konfigurasi wajib dicatat di [PERUBAHAN.md](file:///F:/pnm/smt3/IOT/projek/PERUBAHAN.md).
   - **Dilarang menulis token bot, password WiFi sensitif baru, chat ID, atau kunci API/Firebase di dokumen** (`ATURAN.md`, `PERUBAHAN.md`, maupun kode sumber yang tidak dikecualikan). Gunakan file `.env` untuk kredensial.

---

## BAGIAN 2: CHECKLIST PROGRES

### Tahap 1: Flash Tanpa LDR & Alur Analisis Kontinu

- [~] **1.1 Hapus logika dan tampilan gelap/terang (LDR) di ESP32, Python, dan Telegram**
  - **Cara Mengetes:** Buka `/status` di Telegram, HUD di layar monitor, dan Serial Monitor ESP32.
  - **Hasil yang Diharapkan:** Tidak ada lagi status/tampilan `LDR` atau `Gelap/Terang`.

- [~] **1.2 YOLO + tracking berjalan terus di kedua mode (`PIR+YOLO` butuh PIR aktif 5 detik terakhir, `YOLO ONLY` tidak); ruangan gelap PIR baru menyalakan flash sebentar (jeda >= 10 detik)**
  - **Cara Mengetes:** Uji mode `PIR+YOLO` saat PIR mati vs aktif di ruangan terang dan gelap (picu PIR berulang < 10s dan >= 10s), lalu uji mode `YOLO ONLY`.
  - **Hasil yang Diharapkan:** Tidak pernah macet di status tunggu global; flash dari PIR menyala sebentar dengan jeda minimal 10 detik, dan mode `YOLO ONLY` memproses peringatan tanpa menunggu PIR.

- [~] **1.3 Setiap orang baru yang VALID memicu buzzer, flash, dan foto sekali (gabung peringatan bila bersamaan; hilang < 10s atau ganti ID tetap sama)**
  - **Cara Mengetes:** Masuk 1 orang, duduk diam, lalu orang ke-2 masuk saat orang ke-1 masih ada; uji juga keluar < 10 detik dan masuk 2 orang bersamaan.
  - **Hasil yang Diharapkan:** Orang ke-1 diam tetap `VALID`/`SUDAH DILAPORKAN` tanpa alarm ulang; orang ke-2 masuk memicu 1 alarm baru; 2 orang baru bersamaan digabung jadi 1 peringatan.

- [~] **1.4 `/foto` memakai flash, dan `/flash_on`, `/flash_off`, `/flash_auto` tetap berfungsi**
  - **Cara Mengetes:** Kirim `/foto` saat flash mati, lalu uji `/flash_on`, `/flash_off`, `/flash_auto`.
  - **Hasil yang Diharapkan:** `/foto` menyalakan flash sebentar sebelum mengambil foto; perintah manual flash bekerja normal.

- [~] **1.5 Buzzer 2x (total 2 detik) dan notifikasi hanya jika PIR + YOLO (di mode PIR+YOLO), sekali per orang; ESP32 tidak restart saat flash menyala**
  - **Cara Mengetes:** Uji PIR tanpa orang, orang tanpa PIR (mode `PIR+YOLO`), lalu orang + PIR berulang sambil pantau Serial Monitor & `uptime` `/status`.
  - **Hasil yang Diharapkan:** Buzzer & notif hanya aktif saat PIR (<= 5s) + orang VALID, ESP32 tidak restart dan `uptime` terus bertambah.

---

### Tahap 2: Validasi `yolov8n-pose` + Syarat Gerak & Fitur Baru Telegram/Python

- [~] **2.1 Gunakan `yolov8n-pose.pt` (tanpa jalur label lama): titik >= 0.50 (2 bahu atau 1 bahu + 1 pinggul, total >= 5), susunan wajar, 3/5 frame, & pernah bergerak**
  - **Cara Mengetes:** Arahkan kamera ke ruangan berisi barang/motor parkir saja, lalu uji orang berdiri, duduk, setengah badan, dan pengendara motor.
  - **Hasil yang Diharapkan:** Motor parkir/benda diam tidak pernah lolos (`CALON` abu-abu dengan alasan, atau tidak terdeteksi), tidak memicu buzzer/flash/foto/riwayat, sedangkan manusia bergerak berstatus `CALON -> VALID -> SUDAH DILAPORKAN`.

- [~] **2.2 Uji frame nyata (`foto_riwayat/` & `[u]`) untuk verifikasi nilai titik tubuh dan FPS**
  - **Cara Mengetes:** Jalankan `monitor_yolo_pir.py` dan uji di ruangan berisi motor parkir, orang berdiri, duduk, setengah badan, serta pengendara motor.
  - **Hasil yang Diharapkan:** Semua kotak gagal tampil abu-abu beserta alasan, manusia valid tampil hijau/kuning sesuai status ID, dan FPS tetap lancar.

- [~] **2.3 `/aktif`, `/nonaktif`, dan `/jadwal HH:MM-HH:MM` (melewati tengah malam & `/jadwal off`) tersimpan permanen**
  - **Cara Mengetes:** Kirim `/nonaktif`, picu PIR/orang; kirim `/aktif`; lalu uji `/jadwal 22:00-06:00`, restart script, dan uji `/jadwal off`.
  - **Hasil yang Diharapkan:** Saat nonaktif/di luar jadwal tidak ada flash/buzzer/notif otomatis, perintah manual tetap jalan, dan pengaturan masih tersimpan setelah restart.

- [~] **2.4 Notifikasi putus > 30 detik dan tersambung kembali (sekali per kejadian)**
  - **Cara Mengetes:** Matikan ESP32-CAM saat `monitor_yolo_pir.py` berjalan > 35 detik, lalu nyalakan lagi.
  - **Hasil yang Diharapkan:** Bot mengirim 1 pesan peringatan putus > 30 detik dan 1 pesan koneksi pulih setelah terhubung lagi.

- [~] **2.5 Riwayat SQLite, perintah `/riwayat`, `/rekap`, serta rekap otomatis pukul 21:00**
  - **Cara Mengetes:** Picu 1–2 deteksi orang, lalu kirim `/riwayat` dan `/rekap` di Telegram (dan pantau saat jam 21:00).
  - **Hasil yang Diharapkan:** Waktu, jumlah orang, confidence, dan foto tersimpan di `riwayat_keamanan.db`, `/riwayat` & `/rekap` tampil sesuai data, dan rekap otomatis terkirim pukul 21:00.

- [~] **2.6 Tombol `"Alarm palsu"` di bawah foto Telegram & penyimpanan foto asli tanpa kotak**
  - **Cara Mengetes:** Saat foto peringatan masuk ke Telegram, klik tombol `Alarm palsu` di bawah foto, lalu cek `/riwayat` dan folder `evaluasi_alarm_palsu/`.
  - **Hasil yang Diharapkan:** Status kejadian di SQLite berubah menjadi `ALARM PALSU`, foto asli tanpa kotak tersimpan di `evaluasi_alarm_palsu/`, dan caption foto Telegram diperbarui.

---

### Tahap 3: Aplikasi Flutter + Firebase

- [~] **3.1 Integrasi data & status sistem ke Firebase (tanpa token/kredensial terbuka di repo)**
  - **Cara Mengetes:** Jalankan sistem terhubung Firebase, picu PIR/flash/deteksi orang, lalu cek Firebase Console dan file repo.
  - **Hasil yang Diharapkan:** Status sensor dan log/foto deteksi masuk real-time ke Firebase, tanpa kredensial terbuka di repo/dokumen.

- [~] **3.2 Aplikasi Flutter menampilkan status, riwayat deteksi, dan kontrol perangkat**
  - **Cara Mengetes:** Buka aplikasi Flutter, cek status sensor/riwayat deteksi, lalu tekan tombol kontrol flash/buzzer/mode.
  - **Hasil yang Diharapkan:** Status & riwayat tampil sesuai kondisi alat dan tombol kontrol mengubah status ESP32/Python.

---

### Tahap 4: Notifikasi aplikasi

- [ ] **4.1 Notifikasi push/aplikasi saat orang terdeteksi**
  - **Cara Mengetes:** Aktifkan izin notifikasi Flutter (uji saat app terbuka, di background, dan tertutup), lalu picu deteksi orang.
  - **Hasil yang Diharapkan:** Notifikasi peringatan masuk ke HP dan mengetuknya membuka halaman riwayat/detail kejadian.

---

### Tahap 5: Video langsung lewat Cloudflare (opsional)

- [ ] **5.1 Live stream video dapat diakses dari luar jaringan lokal lewat Cloudflare Tunnel**
  - **Cara Mengetes:** Jalankan `cloudflared`, lalu buka URL stream HTTPS dari HP memakai paket data seluler (di luar WiFi lokal).
  - **Hasil yang Diharapkan:** Live video ESP32-CAM tampil lancar dari luar jaringan lokal.

---

### Tahap 6: Sesuaikan slide presentasi dengan cara kerja sistem

- [ ] **6.1 Pembaruan materi, diagram alur, dan demo pada slide presentasi**
  - **Cara Mengetes:** Cocokkan isi slide (diagram, pin, alur flash/YOLO/buzzer, aplikasi) dengan kode final dan [PERUBAHAN.md](file:///F:/pnm/smt3/IOT/projek/PERUBAHAN.md).
  - **Hasil yang Diharapkan:** Seluruh penjelasan dan diagram di slide sesuai 100% dengan cara kerja sistem aktual.
