"""
Cloud Server Mode (Cara B2): 100% Tanpa Perangkat/Tunnel Lokal.

ESP32-CAM terhubung langsung ke internet/WiFi dan mengirim:
  - POST /api/device/heartbeat  -> status sensor (PIR, flash, RSSI, uptime) + mengambil antrean perintah (buzzer, flash, capture)
  - POST /api/device/frame      -> frame JPEG kamera untuk analisis YOLOv8-Pose dan respon perintah /foto

Server ini menjalankan:
  - Inferensi YOLOv8-Pose + tracking 3/5 frame + syarat gerak (memakai modul monitor_yolo_pir.py)
  - Sinkronisasi Firebase Firestore real-time (sistem/status, riwayat_kejadian, sistem/foto_terbaru, perintah_kontrol)
  - Bot Telegram interaktif (seluruh 12+ perintah & tombol inline Alarm palsu)
"""

from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
import hmac
import json
import os
import re
import secrets
import threading
import time
from typing import Any
import uuid

import cv2
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
import numpy as np
import requests
from ultralytics import YOLO
import uvicorn

from firebase_sync import FirebaseSyncManager
import monitor_yolo_pir as m


CLOUD_DEVICE_KEY = os.getenv("CLOUD_DEVICE_KEY", "").strip()
CLOUD_HOST = os.getenv("CLOUD_HOST", "0.0.0.0").strip() or "0.0.0.0"
CLOUD_PORT = int(os.getenv("CLOUD_PORT", os.getenv("PORT", "8000")))
CLOUD_PUBLIC_URL = os.getenv("CLOUD_PUBLIC_URL", "").strip().rstrip("/")
LIVE_VIEW_TOKEN = os.getenv("LIVE_VIEW_TOKEN", "").strip() or secrets.token_urlsafe(18)
CLOUD_ESP32_TIMEOUT_S = float(os.getenv("CLOUD_ESP32_TIMEOUT_S", "12.0"))
CLOUD_FRAME_INTERVAL_IDLE_MS = int(os.getenv("CLOUD_FRAME_INTERVAL_IDLE_MS", "800"))
CLOUD_FRAME_INTERVAL_ACTIVE_MS = int(os.getenv("CLOUD_FRAME_INTERVAL_ACTIVE_MS", "180"))
CLOUD_FRAME_INTERVAL_LIVE_MS = int(os.getenv("CLOUD_FRAME_INTERVAL_LIVE_MS", "60"))
CLOUD_LIVE_VIEW_HOLD_S = float(os.getenv("CLOUD_LIVE_VIEW_HOLD_S", "6.0"))
CLOUD_MAX_FRAME_BYTES = int(os.getenv("CLOUD_MAX_FRAME_BYTES", str(512 * 1024)))  # Maks 512 KB per JPEG


class CloudDeviceBridge:
    """Menjembatani komunikasi Push/Pull antara ESP32-CAM dan server Cloud Python."""

    def __init__(self, esp32_timeout_s: float = CLOUD_ESP32_TIMEOUT_S) -> None:
        self.esp32_timeout_s = float(esp32_timeout_s)
        self._lock = threading.Lock()

        # Frame terbaru dari ESP32 (mentah, cache JPEG, & versi ber-kotak YOLO)
        self._frame: Any = None
        self._raw_jpeg: bytes | None = None
        self._annotated_jpeg: bytes | None = None
        self._frame_ts: float = 0.0
        self._frame_seq: int = 0
        self._frame_ready = threading.Event()
        self._last_live_view_mono: float = 0.0

        # Status heartbeat ESP32
        self._last_heartbeat_mono: float = 0.0
        self._prev_pir: bool | None = None
        self._prev_flash: bool | None = None
        self._prev_flash_mode: str | None = None

        # Antrean perintah keluar menuju ESP32 (dikirim saat heartbeat berikutnya)
        self._pending_cmds: deque[tuple[dict[str, Any], threading.Event]] = deque(maxlen=32)

        # Permintaan capture /foto yang sedang menunggu unggahan frame khusus
        self._capture_waiters: dict[str, dict[str, Any]] = {}

    def is_esp32_online(self, now_mono: float | None = None) -> bool:
        now = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            if self._last_heartbeat_mono <= 0.0:
                return False
            return (now - self._last_heartbeat_mono) <= self.esp32_timeout_s

    def update_heartbeat(self, data: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        """Memproses heartbeat dari ESP32 dan mengembalikan (daftar_perintah, frame_interval_ms)."""
        now_mono = time.monotonic()
        pir_val = bool(data.get("pir", False))
        pir_raw_val = bool(data.get("pir_raw", False))
        flash_val = bool(data.get("flash", False))
        flash_mode_val = str(data.get("flash_mode", "auto"))
        flash_reason_val = str(data.get("flash_reason", "IDLE"))
        flash_on_ms_val = int(data.get("flash_on_ms", 0) or 0)
        uptime_ms_val = int(data.get("uptime_ms", 0) or 0)
        rssi_val = int(data.get("rssi", 0) or 0)

        with m.state_lock:
            m.sensor_state["pir"] = pir_val
            m.sensor_state["pir_raw"] = pir_raw_val
            m.sensor_state["flash"] = flash_val
            m.sensor_state["flash_mode"] = flash_mode_val
            m.sensor_state["flash_reason"] = flash_reason_val
            m.sensor_state["flash_on_ms"] = flash_on_ms_val
            m.sensor_state["uptime_ms"] = uptime_ms_val
            m.sensor_state["status_rx_ts"] = now_mono
            m.sensor_state["rssi"] = rssi_val
            m.sensor_state["online"] = True
            m.runtime_state["video_mode"] = "Cloud Push HTTPS"

        cmds_to_send: list[dict[str, Any]] = []
        ack_events: list[threading.Event] = []
        with self._lock:
            was_offline = self._last_heartbeat_mono == 0.0 or (now_mono - self._last_heartbeat_mono) > self.esp32_timeout_s
            self._last_heartbeat_mono = now_mono

            if was_offline:
                m.log_sistem("CLOUD", f"ESP32-CAM terhubung ke Cloud Server (RSSI={rssi_val} dBm).")
            if self._prev_pir is None or pir_val != self._prev_pir:
                m.log_sistem("PIR", f"{'GERAK TERDETEKSI' if pir_val else 'TIDAK ADA GERAKAN'} (raw={'HIGH' if pir_raw_val else 'LOW'})")
                self._prev_pir = pir_val
            if self._prev_flash is None or flash_val != self._prev_flash or flash_mode_val != self._prev_flash_mode:
                m.log_sistem("FLASH", f"{'NYALA' if flash_val else 'MATI'} (Mode: {flash_mode_val} | Alasan: {flash_reason_val})")
                self._prev_flash = flash_val
                self._prev_flash_mode = flash_mode_val

            while self._pending_cmds:
                cmd_obj, ev = self._pending_cmds.popleft()
                cmds_to_send.append(cmd_obj)
                ack_events.append(ev)

        for ev in ack_events:
            ev.set()

        live_active = (now_mono - self._last_live_view_mono) <= CLOUD_LIVE_VIEW_HOLD_S
        if live_active:
            frame_interval = CLOUD_FRAME_INTERVAL_LIVE_MS
        elif pir_val:
            frame_interval = CLOUD_FRAME_INTERVAL_ACTIVE_MS
        else:
            frame_interval = CLOUD_FRAME_INTERVAL_IDLE_MS
        return cmds_to_send, frame_interval

    def mark_live_viewer_active(self) -> None:
        with self._lock:
            self._last_live_view_mono = time.monotonic()

    def ingest_frame(
        self,
        jpeg_bytes: bytes,
        req_id: str = "",
        flash_used: bool = False,
    ) -> bool:
        """Mendekode JPEG dari ESP32 dan menyimpannya untuk YOLO / permintaan /foto."""
        if not jpeg_bytes:
            return False
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frm = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frm is None:
            m.log_sistem("CLOUD", "Gagal decode JPEG frame dari ESP32.")
            return False

        now_mono = time.monotonic()
        waiter_ev: threading.Event | None = None
        with self._lock:
            self._frame = frm
            self._raw_jpeg = bytes(jpeg_bytes)
            self._frame_ts = now_mono
            self._frame_seq += 1
            self._last_heartbeat_mono = now_mono
            if req_id and req_id in self._capture_waiters:
                w = self._capture_waiters[req_id]
                w["frame"] = frm.copy()
                w["ts"] = now_mono
                w["flash_used"] = bool(flash_used)
                waiter_ev = w["event"]
        self._frame_ready.set()

        with m.state_lock:
            m.sensor_state["online"] = True
            m.runtime_state["video_mode"] = "Cloud Push HTTPS"

        if waiter_ev is not None:
            waiter_ev.set()
        return True

    def set_annotated_frame(self, annotated_bgr, quality: int = 72) -> None:
        if annotated_bgr is None:
            return
        ok, buf = cv2.imencode(".jpg", annotated_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        if not ok:
            return
        with self._lock:
            self._annotated_jpeg = buf.tobytes()

    def get_live_jpeg(self, annotated: bool = True, quality: int = 72) -> bytes | None:
        with self._lock:
            self._last_live_view_mono = time.monotonic()
            if annotated and self._annotated_jpeg is not None:
                return self._annotated_jpeg
            if self._raw_jpeg is not None:
                return self._raw_jpeg
            if self._frame is None:
                return None
            frm = self._frame.copy()
        ok, buf = cv2.imencode(".jpg", frm, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        return buf.tobytes() if ok else None

    def get_latest_frame(self) -> tuple[Any, float, int]:
        with self._lock:
            if self._frame is None:
                return None, 0.0, self._frame_seq
            return self._frame.copy(), self._frame_ts, self._frame_seq

    def wait_for_new_frame(self, last_seq: int, timeout_s: float = 0.5) -> tuple[Any, float, int]:
        self._frame_ready.wait(timeout_s)
        self._frame_ready.clear()
        return self.get_latest_frame()

    def enqueue_command(
        self,
        cmd_obj: dict[str, Any],
        wait_ack: bool = False,
        timeout_s: float = 4.5,
    ) -> tuple[bool, str]:
        """Memasukkan perintah ke antrean ESP32; bila wait_ack=True menunggu ESP32 mengambilnya."""
        if not self.is_esp32_online():
            return False, "ESP32-CAM sedang offline (belum ada heartbeat ke Cloud Server)."

        ev = threading.Event()
        with self._lock:
            self._pending_cmds.append((cmd_obj, ev))

        if not wait_ack:
            return True, "Perintah dijadwalkan untuk ESP32."

        if ev.wait(timeout_s):
            return True, "Perintah diterima oleh ESP32-CAM."
        return False, "Timeout menunggu ESP32-CAM mengambil perintah (koneksi ESP32 lambat/terputus)."

    def request_manual_photo(
        self,
        with_flash: bool = True,
        timeout_s: float = 10.0,
    ) -> tuple[Any, float, bool]:
        """Meminta ESP32 mengambil foto segar (dengan flash pulse bila mati) dan mengunggahnya."""
        if not self.is_esp32_online():
            frm, ts, _ = self.get_latest_frame()
            if frm is not None:
                return frm, max(0.0, time.monotonic() - ts), False
            return None, 0.0, False

        req_id = uuid.uuid4().hex[:10]
        ev = threading.Event()
        with self._lock:
            self._capture_waiters[req_id] = {
                "event": ev,
                "frame": None,
                "ts": 0.0,
                "flash_used": False,
            }
            self._pending_cmds.append(
                (
                    {
                        "type": "capture",
                        "with_flash": bool(with_flash),
                        "req_id": req_id,
                    },
                    threading.Event(),
                )
            )

        try:
            got = ev.wait(timeout_s)
            with self._lock:
                res = self._capture_waiters.pop(req_id, None)
            if got and res and res.get("frame") is not None:
                return res["frame"], max(0.0, time.monotonic() - res["ts"]), bool(res.get("flash_used", False))
        except Exception:
            with self._lock:
                self._capture_waiters.pop(req_id, None)

        # Fallback ke frame terakhir bila capture khusus timeout
        frm, ts, _ = self.get_latest_frame()
        if frm is not None:
            return frm, max(0.0, time.monotonic() - ts), False
        return None, 0.0, False


def format_commands_as_lines(cmds: list[dict[str, Any]], frame_interval_ms: int) -> str:
    """Format respon ringan berbasis baris agar ESP32 dapat mem-parsing tanpa library JSON tambahan."""
    lines = [f"FRAME_INTERVAL_MS={int(frame_interval_ms)}"]
    for c in cmds:
        ctype = str(c.get("type", "")).strip().lower()
        if ctype == "buzzer":
            n = int(c.get("n", 3))
            on_ms = int(c.get("on_ms", 100))
            off_ms = int(c.get("off_ms", 100))
            lines.append(f"CMD buzzer {n} {on_ms} {off_ms}")
        elif ctype == "flash":
            state = str(c.get("state", "auto")).strip().lower()
            ms = int(c.get("ms", 0))
            lines.append(f"CMD flash {state} {ms}")
        elif ctype == "capture":
            wf = 1 if c.get("with_flash", True) else 0
            rid = str(c.get("req_id", "manual")).strip()
            lines.append(f"CMD capture {wf} {rid}")
    return "\n".join(lines) + "\n"


class CloudSecurityService:
    """Mengorkestrasi YOLO, Firebase, Telegram, dan CloudDeviceBridge di Cloud VPS."""

    def __init__(self) -> None:
        self.bridge = CloudDeviceBridge()
        self.analyzer = m.PosePersonAnalyzer()
        self.pir_flash_ctrl = m.PirFlashCooldownController(cooldown_s=m.FLASH_PIR_COOLDOWN_S)
        self.conn_monitor = m.ConnectionMonitor(loss_threshold_s=m.CONNECTION_LOSS_ALERT_S)
        self.fb_sync: FirebaseSyncManager | None = None
        self.model: Any = None
        self.public_url: str = CLOUD_PUBLIC_URL
        self.live_token: str = LIVE_VIEW_TOKEN
        self._total_event = 0
        self._started = False

    def set_public_url(self, url: str) -> None:
        cleaned = (url or "").strip().rstrip("/")
        if not cleaned:
            return
        self.public_url = cleaned
        m.log_sistem("CLOUD", f"Live Camera URL terdaftar untuk aplikasi Flutter: {cleaned}/api/live/frame")
        self._publish_status_now()

    def execute_command(self, cmd_name: str, arg: str = "") -> tuple[bool, str, dict[str, Any]]:
        """Menjalankan seluruh perintah Telegram/Flutter lewat antrean perintah Cloud ESP32."""
        cmd = (cmd_name or "").strip().lower()
        if not cmd.startswith("/"):
            cmd = f"/{cmd}"
        arg = (arg or "").strip()

        if cmd in ("/bantuan", "/start"):
            return True, m.buat_teks_bantuan(), {"pakai_keyboard": True}

        if cmd == "/status":
            with m.state_lock:
                m.sensor_state["online"] = self.bridge.is_esp32_online()
            return True, m.buat_teks_status(settings_mgr=m.settings_manager), {"pakai_keyboard": True}

        if cmd == "/riwayat":
            limit = 5
            if arg:
                try:
                    limit = max(1, min(15, int(arg)))
                except ValueError:
                    return False, "Format: /riwayat atau /riwayat 10 (angka 1-15).", {"pakai_keyboard": False}
            return True, m.buat_teks_riwayat(m.history_db, limit=limit), {"pakai_keyboard": True}

        if cmd == "/rekap":
            tgl = datetime.now().strftime("%Y-%m-%d")
            if arg:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", arg):
                    return False, "Format tanggal salah. Gunakan /rekap atau /rekap YYYY-MM-DD.", {"pakai_keyboard": False}
                tgl = arg
            return True, m.buat_teks_rekap(tgl, m.history_db, otomatis=False), {"pakai_keyboard": True}

        if cmd == "/aktif":
            m.settings_manager.set_aktif(True)
            oto_aktif, ket = m.settings_manager.apakah_otomatis_aktif()
            pesan = f"Sistem pemantauan diaktifkan ({ket})."
            if not oto_aktif:
                pesan += "\nCatatan: saat ini di luar jam jadwal. Kirim /jadwal off jika ingin aktif 24 jam."
            self._publish_status_now()
            return True, pesan, {"pakai_keyboard": True}

        if cmd == "/nonaktif":
            m.settings_manager.set_aktif(False)
            self._publish_status_now()
            return (
                True,
                "Sistem pemantauan DINONAKTIFKAN.\n"
                "Tidak ada buzzer, flash, atau notifikasi otomatis. Perintah manual (/foto, /flash_on, dll) tetap jalan.",
                {"pakai_keyboard": True},
            )

        if cmd == "/jadwal":
            if not arg:
                snap_cfg = m.settings_manager.get_snapshot()
                oto_aktif, ket = m.settings_manager.apakah_otomatis_aktif()
                j_txt = snap_cfg["jadwal"] if snap_cfg["jadwal"] else "Belum diatur (aktif 24 jam)"
                return (
                    True,
                    f"Jadwal saat ini: {j_txt}\nStatus sekarang: {'AKTIF' if oto_aktif else 'NONAKTIF'} ({ket})\n"
                    "Contoh: /jadwal 22:00-06:00 atau /jadwal off",
                    {"pakai_keyboard": True},
                )
            if arg.lower() in ("off", "hapus", "nonaktif", "reset"):
                m.settings_manager.set_jadwal(None)
                self._publish_status_now()
                return True, "Jadwal dihapus. Sistem mengikuti /aktif dan /nonaktif 24 jam.", {"pakai_keyboard": False}
            parsed = m.parse_jadwal_str(arg)
            if not parsed:
                return (
                    False,
                    "Format jadwal tidak valid. Gunakan HH:MM-HH:MM (contoh: /jadwal 22:00-06:00) atau /jadwal off.",
                    {"pakai_keyboard": False},
                )
            m.settings_manager.set_jadwal(parsed)
            oto_aktif, ket = m.settings_manager.apakah_otomatis_aktif()
            self._publish_status_now()
            return True, f"Jadwal disimpan: {parsed}\nStatus sekarang: {'AKTIF' if oto_aktif else 'NONAKTIF'} ({ket})", {"pakai_keyboard": True}

        if cmd == "/flash_on":
            with m.state_lock:
                m.manual_flash_override = True
            ok, msg = self.bridge.enqueue_command({"type": "flash", "state": "on", "ms": 0}, wait_ack=True)
            if ok:
                with m.state_lock:
                    m.sensor_state["flash"] = True
                    m.sensor_state["flash_mode"] = "on"
                self._publish_status_now()
                return True, "Flash ON (Manual): Perintah diterima ESP32-CAM.", {"pakai_keyboard": False}
            return False, f"Gagal menyalakan flash: {msg}", {"pakai_keyboard": False}

        if cmd == "/flash_off":
            with m.state_lock:
                m.manual_flash_override = True
            ok, msg = self.bridge.enqueue_command({"type": "flash", "state": "off", "ms": 0}, wait_ack=True)
            if ok:
                with m.state_lock:
                    m.sensor_state["flash"] = False
                    m.sensor_state["flash_mode"] = "off"
                self._publish_status_now()
                return True, "Flash OFF (Manual): Perintah diterima ESP32-CAM.", {"pakai_keyboard": False}
            return False, f"Gagal mematikan flash: {msg}", {"pakai_keyboard": False}

        if cmd == "/flash_auto":
            with m.state_lock:
                m.manual_flash_override = False
            ok, msg = self.bridge.enqueue_command({"type": "flash", "state": "auto", "ms": 0}, wait_ack=True)
            if ok:
                with m.state_lock:
                    m.sensor_state["flash_mode"] = "auto"
                self._publish_status_now()
                return True, "Mode flash dikembalikan ke OTOMATIS (PIR + YOLO).", {"pakai_keyboard": False}
            return False, f"Mode flash auto gagal dikirim ke ESP32: {msg}", {"pakai_keyboard": False}

        if cmd == "/buzzer":
            ok, msg = self.bridge.enqueue_command(
                {
                    "type": "buzzer",
                    "n": m.MANUAL_BUZZER_N,
                    "on_ms": m.MANUAL_BUZZER_ON_MS,
                    "off_ms": m.MANUAL_BUZZER_OFF_MS,
                },
                wait_ack=True,
            )
            if ok:
                return (
                    True,
                    f"Berhasil: buzzer bunyi {m.MANUAL_BUZZER_N} kali di ESP32 ({m.MANUAL_BUZZER_ON_MS}ms/{m.MANUAL_BUZZER_OFF_MS}ms).",
                    {"pakai_keyboard": False},
                )
            return False, f"Gagal membunyikan buzzer: {msg}", {"pakai_keyboard": False}

        if cmd in ("/mode", "/mode_toggle", "/mode_set"):
            with m.state_lock:
                if cmd == "/mode_set" and arg:
                    target_norm = arg.lower().replace(" ", "")
                    if target_norm in ("pir+yolo", "pir_yolo", "fusion", "true", "1"):
                        m.USE_PIR_FUSION = True
                    elif target_norm in ("yoloonly", "yolo_only", "yolo", "false", "0"):
                        m.USE_PIR_FUSION = False
                    else:
                        return False, f"Nilai mode tidak valid: {arg}", {"pakai_keyboard": False}
                else:
                    m.USE_PIR_FUSION = not m.USE_PIR_FUSION
                mode_baru = "PIR + YOLO Fusion" if m.USE_PIR_FUSION else "YOLO Only"
            self._publish_status_now()
            return True, f"Mode deteksi diubah menjadi: {mode_baru}", {"pakai_keyboard": False}

        if cmd == "/foto":
            frm, umur, pakai_flash = self.bridge.request_manual_photo(with_flash=True, timeout_s=10.0)
            if frm is None:
                return False, "Kamera belum terhubung ke Cloud Server, frame belum tersedia.", {"pakai_keyboard": False}
            jam_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S WIB")
            caption = f"Foto Manual (/foto)\nWaktu: {jam_str}\nUmur frame: {umur:.2f}s"
            if pakai_flash:
                caption += "\nFlash: Aktif sementara"
            if umur > m.MAX_FRAME_AGE_S:
                caption += "\nPERINGATAN: Frame lebih dari 3 detik (koneksi ESP32 mungkin lambat/putus)."
            return True, caption, {
                "frame": frm,
                "umur": umur,
                "pakai_flash_sebentar": pakai_flash,
                "caption": caption,
            }

        if cmd == "/false_alarm":
            try:
                event_id = int(arg)
            except ValueError:
                return False, "ID kejadian tidak valid.", {}
            ok, status_msg, ev = m.history_db.tandai_alarm_palsu(event_id, eval_dir=m.FALSE_ALARM_DIR)
            if ok and ev and self.fb_sync is not None:
                self.fb_sync.enqueue_false_alarm_update(event_id, str(ev.get("false_alarm_at", "")))
            return ok, status_msg, {"event": ev}

        return False, f"Perintah tidak dikenal: {cmd_name}", {}

    def _publish_status_now(self) -> None:
        if self.fb_sync is not None:
            status_payload = m.kumpulkan_status_firebase(m.settings_manager)
            if self.public_url:
                status_payload["live_url"] = f"{self.public_url}/api/live/frame"
                status_payload["live_token"] = self.live_token
            self.fb_sync.publish_status(status_payload)

    def _dispatch_cloud_alert(self, event: m.DetectionAlertEvent, raw_frame) -> None:
        self._total_event += 1
        event_seq = self._total_event

        m.log_sistem("BUZZER", f"Orang baru VALID (ID={event.logical_ids}) -> kirim perintah buzzer 2x ke ESP32 via Cloud")
        self.bridge.enqueue_command(
            {
                "type": "buzzer",
                "n": m.ALERT_BUZZER_N,
                "on_ms": m.ALERT_BUZZER_ON_MS,
                "off_ms": m.ALERT_BUZZER_OFF_MS,
            },
            wait_ack=False,
        )

        def _worker() -> None:
            photo_raw = raw_frame.copy()
            photo_boxed = photo_raw.copy()
            m.gambar_kotak_analisis(photo_boxed, event.annotated_boxes)

            os.makedirs(m.HISTORY_PHOTO_DIR, exist_ok=True)
            ts_file = event.timestamp_dt.strftime("%Y%m%d_%H%M%S_%f")[:-3]
            boxed_path = os.path.join(m.HISTORY_PHOTO_DIR, f"event_{ts_file}_boxed.jpg")
            raw_path = os.path.join(m.HISTORY_PHOTO_DIR, f"event_{ts_file}_raw.jpg")
            cv2.imwrite(boxed_path, photo_boxed)
            cv2.imwrite(raw_path, photo_raw)

            event_id = m.history_db.simpan_kejadian(
                ts_dt=event.timestamp_dt,
                person_count=event.person_count,
                max_conf=event.max_conf,
                avg_conf=event.avg_conf,
                photo_path=boxed_path,
                raw_photo_path=raw_path,
            )

            if self.fb_sync is not None:
                self.fb_sync.enqueue_event(
                    {
                        "event_id": int(event_id),
                        "timestamp": event.timestamp_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "date_str": event.timestamp_dt.strftime("%Y-%m-%d"),
                        "person_count": int(event.person_count),
                        "max_confidence": round(float(event.max_conf), 4),
                        "avg_confidence": round(float(event.avg_conf), 4),
                        "mode": "PIR+YOLO" if event.fusion_mode else "YOLO Only",
                        "logical_ids": [int(lid) for lid in event.logical_ids],
                        "created_at_ms": int(event.timestamp_dt.timestamp() * 1000),
                    },
                    photo_boxed,
                )

            jam_str = event.timestamp_dt.strftime("%d/%m/%Y %H:%M:%S WIB")
            mode_str = "PIR + YOLO (Terverifikasi)" if event.fusion_mode else "YOLO Only"
            caption = (
                f"PERINGATAN #{event_seq} (ID #{event_id}): Terdeteksi {event.person_count} orang baru!\n"
                f"ID Orang: {', '.join(f'#{lid}' for lid in event.logical_ids)}\n"
                f"Waktu: {jam_str}\n"
                f"Confidence: maks {event.max_conf:.0%}\n"
                f"Mode: {mode_str}"
            )
            inline_btn = {
                "inline_keyboard": [[{"text": "Alarm palsu", "callback_data": f"false_alarm:{event_id}"}]]
            }
            m.log_sistem("ALERT", f"#{event_seq} (DB ID #{event_id}) {event.person_count} orang baru VALID -> Kirim Telegram & Firestore!")
            m.kirim_foto_telegram(
                photo_boxed,
                caption,
                async_mode=False,
                inline_keyboard=inline_btn,
                on_sent=lambda mid, eid=event_id: m.history_db.update_telegram_message_id(eid, mid),
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _yolo_loop(self) -> None:
        last_seq = 0
        last_recap_check_ts = 0.0
        last_frame_proc_ts = time.monotonic()
        fps_smooth = 0.0

        while not m.stop_event.is_set():
            frm, frm_ts, seq = self.bridge.wait_for_new_frame(last_seq, timeout_s=0.5)
            now_mono = time.monotonic()
            esp_online = self.bridge.is_esp32_online(now_mono)

            with m.state_lock:
                m.sensor_state["online"] = esp_online
                if not esp_online:
                    m.sensor_state["pir"] = False
                    m.sensor_state["pir_raw"] = False
                    m.sensor_state["flash"] = False
                pir_aktif = m.sensor_state["pir"]
                flash_on = m.sensor_state["flash"]
                flash_mode_esp = m.sensor_state["flash_mode"]
                fusion_mode = m.USE_PIR_FUSION
                manual_flash = m.manual_flash_override or (flash_mode_esp in ("on", "off"))

            otomatis_aktif, _ = m.settings_manager.apakah_otomatis_aktif()

            # Flash ruangan gelap saat PIR baru aktif (jeda minimal 10 detik)
            if esp_online and self.pir_flash_ctrl.update(now_mono, pir_aktif, flash_on, manual_flash, otomatis_aktif):
                m.log_sistem("FLASH", "PIR baru aktif -> kirim flash pulse ke ESP32 via Cloud (jeda >= 10s)")
                self.bridge.enqueue_command(
                    {"type": "flash", "state": "pulse", "ms": m.FLASH_PIR_DURATION_MS},
                    wait_ack=False,
                )

            frame_age = (now_mono - frm_ts) if (frm is not None and frm_ts > 0.0) else None
            cam_ok = frame_age is not None and frame_age <= m.MAX_FRAME_AGE_S

            conn_evt, conn_dur = self.conn_monitor.update(now_mono, esp_online, cam_ok)
            if conn_evt == "DISCONNECTED":
                msg_putus = (
                    f"PERINGATAN KONEKSI: ESP32 atau kamera terputus > {m.CONNECTION_LOSS_ALERT_S:.0f} detik! "
                    f"(ESP32: {'Online' if esp_online else 'Offline'}, Kamera: {'OK' if cam_ok else 'Terputus'})"
                )
                m.log_sistem("KONEKSI", msg_putus)
                threading.Thread(target=m.kirim_pesan_telegram, args=(msg_putus,), daemon=True).start()
            elif conn_evt == "RECONNECTED":
                msg_pulih = f"KONEKSI PULIH: ESP32-CAM kembali tersambung ke Cloud Server (terputus {conn_dur:.0f} detik)."
                m.log_sistem("KONEKSI", msg_pulih)
                threading.Thread(target=m.kirim_pesan_telegram, args=(msg_pulih,), daemon=True).start()

            if now_mono - last_recap_check_ts >= 15.0:
                last_recap_check_ts = now_mono
                teks_rekap = m.cek_rekap_harian_otomatis(datetime.now(), m.settings_manager, m.history_db)
                if teks_rekap:
                    m.log_sistem("REKAP", "Mengirim rekap otomatis pukul 21:00 ke Telegram...")
                    threading.Thread(target=m.kirim_pesan_telegram, args=(teks_rekap,), daemon=True).start()

            if frm is not None and seq != last_seq and cam_ok:
                last_seq = seq
                dt = now_mono - last_frame_proc_ts
                last_frame_proc_ts = now_mono
                if dt > 0:
                    inst_fps = 1.0 / dt
                    fps_smooth = inst_fps if fps_smooth == 0.0 else (0.85 * fps_smooth + 0.15 * inst_fps)

                results = self.model.track(
                    frm,
                    persist=True,
                    conf=m.CONF_THRESH,
                    imgsz=m.IMG_SZ,
                    verbose=False,
                )
                candidates = self.analyzer.extract_candidates(results[0] if results else None)
                analysis = self.analyzer.process_candidates(
                    candidates=candidates,
                    now=now_mono,
                    pir_active=pir_aktif,
                    fusion_mode=fusion_mode,
                    allow_alerts=otomatis_aktif,
                )

                with m.state_lock:
                    m.runtime_state["fps"] = fps_smooth
                    m.runtime_state["frame_age"] = frame_age
                    m.runtime_state["person_valid"] = analysis.valid_person_count > 0
                    m.runtime_state["person_count"] = analysis.valid_person_count

                # Simpan frame ber-kotak YOLO untuk Live Camera di aplikasi Flutter/browser
                vis_frame = frm.copy()
                m.gambar_kotak_analisis(vis_frame, analysis.boxes)
                self.bridge.set_annotated_frame(vis_frame)

                if analysis.alert_event is not None:
                    self._dispatch_cloud_alert(analysis.alert_event, frm)
            else:
                with m.state_lock:
                    m.runtime_state["frame_age"] = frame_age
                    if not cam_ok:
                        m.runtime_state["person_valid"] = False
                        m.runtime_state["person_count"] = 0

            self._publish_status_now()

    def _telegram_loop(self) -> None:
        if not m.telegram_sudah_dikonfigurasi():
            m.log_sistem("TELEGRAM", "Polling Telegram dilewati karena BOT_TOKEN/CHAT_ID belum diisi.")
            return

        session = requests.Session()
        m.set_menu_perintah_telegram(session)

        startup_epoch = time.time()
        offset = 0
        base_url = f"https://api.telegram.org/bot{m.BOT_TOKEN}/getUpdates"

        while not m.stop_event.is_set():
            try:
                res = session.get(base_url, params={"offset": offset, "timeout": 0}, timeout=10)
                if res.status_code != 200:
                    break
                updates = res.json().get("result", [])
                if not updates:
                    break
                offset = updates[-1]["update_id"] + 1
            except (requests.RequestException, ValueError):
                break

        m.log_sistem("TELEGRAM", "Bot Telegram (Mode Cloud B2) siap menerima perintah pemilik.")

        while not m.stop_event.is_set():
            try:
                res = session.get(
                    base_url,
                    params={
                        "offset": offset,
                        "timeout": 15,
                        "allowed_updates": json.dumps(["message", "callback_query"]),
                    },
                    timeout=22,
                )
                if res.status_code != 200:
                    m.stop_event.wait(3.0)
                    continue
                data = res.json()
                if not data.get("ok"):
                    m.stop_event.wait(3.0)
                    continue

                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    cb = upd.get("callback_query")
                    if cb:
                        m.tangani_callback_telegram(cb, session, db=m.history_db, fb_sync=self.fb_sync)
                        continue

                    msg = upd.get("message")
                    if not msg:
                        continue
                    sender_chat_id = str(msg.get("chat", {}).get("id", ""))
                    if sender_chat_id != str(m.CHAT_ID):
                        continue
                    if msg.get("date", 0) < startup_epoch - 2:
                        continue

                    raw_text = (msg.get("text") or "").strip()
                    parts = raw_text.split(maxsplit=1)
                    cmd = m.ekstrak_perintah(parts[0]) if parts else ""
                    arg = parts[1].strip() if len(parts) > 1 else ""
                    if not cmd.startswith("/"):
                        continue

                    m.log_sistem("TELEGRAM", f"Perintah diterima (Cloud): {raw_text}")
                    ok, pesan, extra = self.execute_command(cmd, arg)
                    if cmd == "/foto":
                        if ok and extra.get("frame") is not None:
                            ok_send = m.kirim_foto_telegram(extra["frame"], extra["caption"], async_mode=False)
                            if not ok_send:
                                m.kirim_pesan_telegram("Gagal mengirim foto ke Telegram.", session=session)
                        else:
                            m.kirim_pesan_telegram(pesan, session=session)
                    else:
                        m.kirim_pesan_telegram(
                            pesan,
                            session=session,
                            pakai_keyboard=bool(extra.get("pakai_keyboard", True)),
                        )
            except (requests.RequestException, ValueError) as e:
                m.log_sistem("TELEGRAM", f"Error koneksi polling Telegram: {e}")
                m.stop_event.wait(3.0)

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        m.stop_event.clear()

        if not CLOUD_DEVICE_KEY:
            m.log_sistem("CLOUD", "PERINGATAN: CLOUD_DEVICE_KEY kosong di .env! Semua permintaan ESP32 akan ditolak (401).")

        m.log_sistem("YOLO", f"Memuat model pose {m.POSE_MODEL_PATH} untuk Cloud Server...")
        self.model = YOLO(m.POSE_MODEL_PATH)

        self.fb_sync = FirebaseSyncManager(
            cred_path=m.FIREBASE_CRED_PATH,
            enabled=m.FIREBASE_ENABLED,
            stop_event=m.stop_event,
            log_fn=m.log_sistem,
            command_handler=self.execute_command,
        )
        self.fb_sync.start()

        threading.Thread(target=self._yolo_loop, daemon=True, name="cloud-yolo").start()
        threading.Thread(target=self._telegram_loop, daemon=True, name="cloud-telegram").start()
        m.log_sistem("CLOUD", f"Cloud Server B2 aktif di {CLOUD_HOST}:{CLOUD_PORT} (menunggu koneksi ESP32-CAM).")

    def stop(self) -> None:
        m.stop_event.set()
        if self.fb_sync is not None:
            self.fb_sync.shutdown()


service = CloudSecurityService()


def verify_device_key(x_device_key: str | None) -> None:
    if not CLOUD_DEVICE_KEY:
        raise HTTPException(status_code=503, detail="CLOUD_DEVICE_KEY belum diatur di server.")
    if not x_device_key or not hmac.compare_digest(x_device_key.strip(), CLOUD_DEVICE_KEY):
        raise HTTPException(status_code=401, detail="Device key tidak valid.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    service.start()
    try:
        yield
    finally:
        service.stop()


app = FastAPI(
    title="Keamanan Ruangan IoT Cloud Server (B2)",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/")
@app.get("/health")
def health_check() -> dict[str, Any]:
    _, frm_ts, _ = service.bridge.get_latest_frame()
    age = round(max(0.0, time.monotonic() - frm_ts), 2) if frm_ts > 0.0 else None
    return {
        "ok": True,
        "service": "keamanan-ruangan-iot",
        "mode": "cloud_b2",
        "esp32_online": service.bridge.is_esp32_online(),
        "frame_age_s": age,
    }


@app.post("/api/device/heartbeat")
async def device_heartbeat(
    request: Request,
    x_device_key: str | None = Header(default=None),
    resp_format: str = Query(default="lines", alias="format"),
):
    verify_device_key(x_device_key)
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Payload harus berupa objek JSON.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"JSON tidak valid: {e}") from e

    cmds, frame_interval_ms = service.bridge.update_heartbeat(payload)
    if resp_format == "json":
        return JSONResponse(
            {
                "ok": True,
                "frame_interval_ms": frame_interval_ms,
                "commands": cmds,
            }
        )
    return PlainTextResponse(format_commands_as_lines(cmds, frame_interval_ms))


@app.post("/api/device/frame")
async def device_frame(
    request: Request,
    x_device_key: str | None = Header(default=None),
    x_capture_req_id: str | None = Header(default=""),
    x_flash_used: str | None = Header(default="0"),
):
    verify_device_key(x_device_key)
    body = await request.body()
    if not body or len(body) > CLOUD_MAX_FRAME_BYTES:
        raise HTTPException(status_code=400, detail="Ukuran frame JPEG kosong atau melebihi batas.")

    flash_used = str(x_flash_used or "").strip().lower() in ("1", "true", "yes")
    ok = service.bridge.ingest_frame(
        body,
        req_id=(x_capture_req_id or "").strip(),
        flash_used=flash_used,
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Gagal mendekode gambar JPEG.")
    return {"ok": True}


def verify_live_token(token_query: str | None, x_live_token: str | None) -> None:
    candidate = (x_live_token or token_query or "").strip()
    if not candidate or not hmac.compare_digest(candidate, service.live_token):
        raise HTTPException(status_code=401, detail="Token live camera tidak valid.")


@app.post("/api/internal/public-url")
async def register_public_url(request: Request) -> dict[str, Any]:
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="Hanya dapat dipanggil dari localhost.")
    body = await request.json()
    url = str((body or {}).get("url", "")).strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="URL tidak valid.")
    service.set_public_url(url)
    return {
        "ok": True,
        "live_frame_url": f"{service.public_url}/api/live/frame",
        "live_stream_url": f"{service.public_url}/api/live/stream?token={service.live_token}",
    }


@app.get("/api/live/frame")
def live_frame(
    annotated: int = Query(default=1),
    token: str | None = Query(default=None),
    x_live_token: str | None = Header(default=None),
):
    verify_live_token(token, x_live_token)
    jpeg = service.bridge.get_live_jpeg(annotated=(annotated != 0))
    if jpeg is None:
        raise HTTPException(status_code=503, detail="Belum ada frame dari ESP32-CAM.")
    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/live/stream")
def live_stream(
    annotated: int = Query(default=1),
    token: str | None = Query(default=None),
    x_live_token: str | None = Header(default=None),
):
    verify_live_token(token, x_live_token)

    def _mjpeg_generator():
        while not m.stop_event.is_set():
            jpeg = service.bridge.get_live_jpeg(annotated=(annotated != 0))
            if jpeg is not None:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(jpeg)).encode("ascii") + b"\r\n\r\n"
                    + jpeg
                    + b"\r\n"
                )
            time.sleep(0.08)

    return StreamingResponse(
        _mjpeg_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


if __name__ == "__main__":
    uvicorn.run(app, host=CLOUD_HOST, port=CLOUD_PORT, log_level="info")
