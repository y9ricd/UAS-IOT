import base64
from datetime import datetime, timezone
import json
import os
import queue
import threading
import time
from typing import Any, Callable

import cv2

try:
    import firebase_admin
    from firebase_admin import credentials, firestore
    from google.cloud.firestore_v1.base_query import FieldFilter
    FIREBASE_SDK_AVAILABLE = True
except ImportError:
    firebase_admin = None
    credentials = None
    firestore = None
    FieldFilter = None
    FIREBASE_SDK_AVAILABLE = False


COLLECTION_SISTEM = "sistem"
DOC_STATUS = "status"
DOC_FOTO_TERBARU = "foto_terbaru"
COLLECTION_RIWAYAT = "riwayat_kejadian"
COLLECTION_PERINTAH = "perintah_kontrol"

STATUS_MIN_INTERVAL_S = 3.0
HEARTBEAT_INTERVAL_S = 30.0
COMMAND_MAX_AGE_S = 30.0
THUMBNAIL_TARGET_BYTES = 50 * 1024  # Target ukuran thumbnail Base64 <= 50 KB

STATUS_TRIGGER_KEYS = (
    "python_online",
    "esp32_online",
    "video_mode",
    "pir",
    "orang_terdeteksi",
    "jumlah_orang",
    "flash",
    "flash_mode",
    "mode_deteksi",
    "sistem_aktif",
    "otomatis_aktif",
    "jadwal",
    "status_oto_ket",
    "live_url",
)
STATUS_HEARTBEAT_KEYS = ("rssi", "uptime_ms")

_THUMB_PROFILES = (
    (480, 72),
    (400, 65),
    (360, 58),
    (320, 52),
    (280, 45),
    (240, 38),
    (200, 30),
    (160, 24),
)


def _default_log(kategori: str, pesan: str) -> None:
    jam = datetime.now().strftime("%H:%M:%S")
    print(f"[{jam}] [{kategori}] {pesan}")


def _to_utc_datetime(ts_val: Any) -> datetime | None:
    """Mengonversi timestamp Firestore/datetime menjadi datetime UTC-aware."""
    if ts_val is None:
        return None
    if isinstance(ts_val, datetime):
        if ts_val.tzinfo is None:
            return ts_val.replace(tzinfo=timezone.utc)
        return ts_val.astimezone(timezone.utc)
    if hasattr(ts_val, "to_datetime"):
        dt = ts_val.to_datetime()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


def hitung_umur_perintah_detik(created_at: Any, server_read_time: Any) -> float | None:
    """Menghitung umur perintah (detik) berbasis server timestamp Firestore, bukan jam klien."""
    created_dt = _to_utc_datetime(created_at)
    server_dt = _to_utc_datetime(server_read_time)
    if created_dt is None or server_dt is None:
        return None
    return max(0.0, (server_dt - created_dt).total_seconds())


def ekstrak_trigger_status(status_dict: dict[str, Any]) -> dict[str, Any]:
    """Mengambil field status pemicu tulis (mengabaikan RSSI dan uptime yang ikut heartbeat)."""
    return {k: status_dict.get(k) for k in STATUS_TRIGGER_KEYS}


def perlu_kirim_status(
    prev_trigger: dict[str, Any] | None,
    current_trigger: dict[str, Any],
    elapsed_s: float,
    min_interval_s: float = STATUS_MIN_INTERVAL_S,
    heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
) -> tuple[bool, str]:
    """Menentukan apakah status perlu ditulis ke Firestore (initial, berubah >= 3s, atau heartbeat 30s)."""
    if prev_trigger is None:
        return True, "initial"
    if elapsed_s >= heartbeat_interval_s:
        return True, "heartbeat"
    if current_trigger != prev_trigger and elapsed_s >= min_interval_s:
        return True, "changed"
    return False, ""


def kompres_thumbnail_base64(
    frame_bgr,
    target_bytes: int = THUMBNAIL_TARGET_BYTES,
) -> tuple[str, int, int]:
    """Mengubah frame BGR menjadi JPEG Base64 ringkas dengan target <= 50 KB."""
    if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
        return "", 0, 0

    h, w = frame_bgr.shape[:2]
    if h <= 0 or w <= 0:
        return "", 0, 0

    last_b64 = ""
    last_raw_len = 0
    last_b64_len = 0

    for max_w, quality in _THUMB_PROFILES:
        if w > max_w:
            scale = max_w / float(w)
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, int(round(h * scale)))
            resized = cv2.resize(frame_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)
        else:
            resized = frame_bgr

        ok, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        if not ok:
            continue

        raw_bytes = buf.tobytes()
        b64_str = base64.b64encode(raw_bytes).decode("ascii")
        b64_len = len(b64_str)

        last_b64 = b64_str
        last_raw_len = len(raw_bytes)
        last_b64_len = b64_len

        if b64_len <= target_bytes:
            return b64_str, len(raw_bytes), b64_len

    return last_b64, last_raw_len, last_b64_len


def klaim_perintah_transaksi(
    db: Any,
    cmd_ref: Any,
    server_ts_sentinel: Any = None,
    max_age_s: float = COMMAND_MAX_AGE_S,
    run_in_transaction: Callable | None = None,
) -> tuple[str, dict[str, Any] | None, float | None]:
    """
    Mengklaim perintah secara atomik via transaksi Firestore agar hanya dijalankan sekali
    dan mengabaikan perintah yang lebih lama dari 30 detik (berdasar server timestamp).
    Mengembalikan (hasil, data_perintah, umur_detik) dengan hasil:
    'claimed' | 'expired' | 'skip' | 'pending_ts' | 'missing'.
    """
    ts_val = server_ts_sentinel
    if ts_val is None and firestore is not None:
        ts_val = firestore.SERVER_TIMESTAMP

    def _txn_body(txn) -> tuple[str, dict[str, Any] | None, float | None]:
        snap = cmd_ref.get(transaction=txn)
        if not snap.exists:
            return "missing", None, None

        data = snap.to_dict() or {}
        if data.get("status") != "pending":
            return "skip", data, None

        created_ts = data.get("created_at") or getattr(snap, "create_time", None)
        read_ts = getattr(snap, "read_time", None)
        age_s = hitung_umur_perintah_detik(created_ts, read_ts)

        if age_s is None:
            return "pending_ts", data, None

        if age_s > max_age_s:
            txn.update(
                cmd_ref,
                {
                    "status": "expired",
                    "result_message": f"Perintah diabaikan karena kedaluwarsa ({age_s:.1f}s > {int(max_age_s)}s).",
                    "processed_at": ts_val,
                },
            )
            return "expired", data, age_s

        txn.update(
            cmd_ref,
            {
                "status": "processing",
                "claimed_at": ts_val,
            },
        )
        return "claimed", data, age_s

    if run_in_transaction is not None:
        return run_in_transaction(_txn_body)

    txn = db.transaction()

    @firestore.transactional
    def _wrapped(t):
        return _txn_body(t)

    return _wrapped(txn)


class FirebaseSyncManager:
    """Sinkronisasi status, riwayat kejadian, foto manual, dan antrean perintah ke Firestore."""

    def __init__(
        self,
        cred_path: str,
        enabled: bool = True,
        stop_event: threading.Event | None = None,
        log_fn: Callable[[str, str], None] = _default_log,
        command_handler: Callable[[str, str], tuple[bool, str, dict[str, Any]]] | None = None,
        db_client: Any = None,
        status_min_interval_s: float = STATUS_MIN_INTERVAL_S,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        command_max_age_s: float = COMMAND_MAX_AGE_S,
        thumbnail_target_bytes: int = THUMBNAIL_TARGET_BYTES,
    ) -> None:
        self.cred_path = cred_path
        self.enabled = enabled
        self.stop_event = stop_event or threading.Event()
        self.log = log_fn
        self.command_handler = command_handler
        self.db = db_client
        self.status_min_interval_s = float(status_min_interval_s)
        self.heartbeat_interval_s = float(heartbeat_interval_s)
        self.command_max_age_s = float(command_max_age_s)
        self.thumbnail_target_bytes = int(thumbnail_target_bytes)

        self._started = False
        self._status_lock = threading.Lock()
        self._latest_status: dict[str, Any] | None = None
        self._last_sent_trigger: dict[str, Any] | None = None
        self._last_status_write_mono = 0.0
        self._status_wake = threading.Event()

        self._upload_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=64)
        self._cmd_queue: queue.Queue[str] = queue.Queue(maxsize=64)
        self._inflight_lock = threading.Lock()
        self._inflight_cmd_ids: set[str] = set()

        self._err_lock = threading.Lock()
        self._last_err_ts: dict[str, float] = {}
        self._watch = None

    def _log_rate_limited(self, key: str, pesan: str, min_gap_s: float = 15.0) -> None:
        now = time.monotonic()
        with self._err_lock:
            prev = self._last_err_ts.get(key, 0.0)
            if now - prev < min_gap_s:
                return
            self._last_err_ts[key] = now
        self.log("FIREBASE", pesan)

    def start(self) -> bool:
        """Menginisialisasi koneksi Firestore dan menjalankan thread background."""
        if not self.enabled:
            self.log("FIREBASE", "Sinkronisasi Firebase dinonaktifkan (FIREBASE_ENABLED=false).")
            return False

        if self.db is None:
            if not FIREBASE_SDK_AVAILABLE:
                self.log("FIREBASE", "Library firebase-admin belum terinstal; berjalan dalam mode lokal saja.")
                return False

            cred_json_raw = os.getenv("FIREBASE_CRED_JSON", "").strip()
            cred_obj = None
            if cred_json_raw:
                try:
                    if not cred_json_raw.startswith("{"):
                        cred_json_raw = base64.b64decode(cred_json_raw).decode("utf-8")
                    cred_dict = json.loads(cred_json_raw)
                    cred_obj = credentials.Certificate(cred_dict)
                except Exception as e:
                    self.log("FIREBASE", f"Gagal membaca FIREBASE_CRED_JSON ({e}); sinkronisasi dilewati.")
                    return False
            else:
                if not self.cred_path or not os.path.exists(self.cred_path):
                    self.log("FIREBASE", f"File kredensial tidak ditemukan ({self.cred_path}); sinkronisasi dilewati.")
                    return False
                try:
                    cred_obj = credentials.Certificate(self.cred_path)
                except Exception as e:
                    self.log("FIREBASE", f"Gagal memuat file kredensial ({e}); sinkronisasi dilewati.")
                    return False

            try:
                if not firebase_admin._apps:
                    firebase_admin.initialize_app(cred_obj)
                self.db = firestore.client()
            except Exception as e:
                self.log("FIREBASE", f"Gagal inisialisasi Firebase ({e}); deteksi lokal tetap jalan.")
                return False

        if self._started:
            return True
        self._started = True

        threading.Thread(target=self._status_loop, daemon=True, name="fb-status").start()
        threading.Thread(target=self._upload_loop, daemon=True, name="fb-upload").start()
        if self.command_handler is not None:
            threading.Thread(target=self._command_worker_loop, daemon=True, name="fb-cmd-worker").start()
            threading.Thread(target=self._command_watch_loop, daemon=True, name="fb-cmd-watch").start()

        self.log("FIREBASE", "Sinkronisasi Firestore aktif (status >=3s, heartbeat 30s, perintah <=30s).")
        return True

    def publish_status(self, status_dict: dict[str, Any]) -> None:
        """Memperbarui snapshot status terbaru tanpa memblokir loop utama."""
        if not self.enabled or self.db is None:
            return
        with self._status_lock:
            prev_trigger = ekstrak_trigger_status(self._latest_status) if self._latest_status is not None else None
            new_trigger = ekstrak_trigger_status(status_dict)
            self._latest_status = dict(status_dict)
        if prev_trigger != new_trigger:
            self._status_wake.set()

    def _write_status_once(self, reason: str, snapshot: dict[str, Any]) -> bool:
        if self.db is None:
            return False
        ts_sentinel = firestore.SERVER_TIMESTAMP if firestore is not None else None
        payload = dict(snapshot)
        payload["last_heartbeat_ms"] = int(time.time() * 1000)
        if ts_sentinel is not None:
            payload["updated_at"] = ts_sentinel

        try:
            self.db.collection(COLLECTION_SISTEM).document(DOC_STATUS).set(payload, merge=True)
            with self._status_lock:
                self._last_sent_trigger = ekstrak_trigger_status(snapshot)
                self._last_status_write_mono = time.monotonic()
            if reason != "heartbeat":
                self.log(
                    "FIREBASE",
                    f"Status tersinkron ({reason}): pir={snapshot.get('pir')} "
                    f"orang={snapshot.get('jumlah_orang')} flash={snapshot.get('flash')} "
                    f"mode={snapshot.get('mode_deteksi')} aktif={snapshot.get('otomatis_aktif')}",
                )
            return True
        except Exception as e:
            self._log_rate_limited("status_write", f"Gagal kirim status ke Firestore (internet putus?): {e}")
            return False

    def _status_loop(self) -> None:
        while not self.stop_event.is_set():
            wait_s = 1.0
            should_send = False
            send_reason = ""
            snapshot_copy: dict[str, Any] | None = None

            with self._status_lock:
                if self._latest_status is not None:
                    now_mono = time.monotonic()
                    elapsed = now_mono - self._last_status_write_mono
                    cur_trigger = ekstrak_trigger_status(self._latest_status)
                    should_send, send_reason = perlu_kirim_status(
                        prev_trigger=self._last_sent_trigger,
                        current_trigger=cur_trigger,
                        elapsed_s=elapsed,
                        min_interval_s=self.status_min_interval_s,
                        heartbeat_interval_s=self.heartbeat_interval_s,
                    )
                    if should_send:
                        snapshot_copy = dict(self._latest_status)
                    elif cur_trigger != self._last_sent_trigger:
                        wait_s = max(0.1, min(1.0, self.status_min_interval_s - elapsed))
                    else:
                        wait_s = max(0.5, min(2.0, self.heartbeat_interval_s - elapsed))

            if should_send and snapshot_copy is not None:
                ok = self._write_status_once(send_reason, snapshot_copy)
                wait_s = 5.0 if not ok else 0.5

            self._status_wake.wait(wait_s)
            self._status_wake.clear()

    def enqueue_event(self, event_payload: dict[str, Any], frame_bgr) -> None:
        """Memasukkan riwayat kejadian + thumbnail <= 50 KB ke antrean unggah non-blocking."""
        if not self.enabled or self.db is None:
            return
        frame_copy = frame_bgr.copy() if frame_bgr is not None else None
        item = ("event", {"payload": dict(event_payload), "frame": frame_copy})
        self._put_upload_nonblocking(item)

    def enqueue_false_alarm_update(self, event_id: int, false_alarm_at: str) -> None:
        """Menyelaraskan status alarm palsu ke dokumen riwayat Firestore."""
        if not self.enabled or self.db is None:
            return
        self._put_upload_nonblocking(
            ("false_alarm", {"event_id": int(event_id), "false_alarm_at": false_alarm_at})
        )

    def _encode_and_publish_manual_photo(
        self,
        frame_bgr,
        umur_s: float,
        flash_dipakai: bool,
    ) -> tuple[bool, int, str]:
        """Mengunggah foto manual (<= 50 KB) ke dokumen sistem/foto_terbaru dan mengembalikan Base64."""
        if not self.enabled or self.db is None or frame_bgr is None:
            return False, 0, ""
        b64_str, raw_bytes, b64_bytes = kompres_thumbnail_base64(
            frame_bgr, target_bytes=self.thumbnail_target_bytes
        )
        if not b64_str:
            return False, 0, ""

        ts_sentinel = firestore.SERVER_TIMESTAMP if firestore is not None else None
        doc_data: dict[str, Any] = {
            "thumbnail_base64": b64_str,
            "size_bytes": raw_bytes,
            "b64_bytes": b64_bytes,
            "umur_frame_s": round(float(umur_s), 2),
            "flash_dipakai": bool(flash_dipakai),
            "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "created_at_ms": int(time.time() * 1000),
        }
        if ts_sentinel is not None:
            doc_data["updated_at"] = ts_sentinel

        try:
            self.db.collection(COLLECTION_SISTEM).document(DOC_FOTO_TERBARU).set(doc_data)
            self.log("FIREBASE", f"Foto manual tersimpan di Firestore ({raw_bytes} B JPEG / {b64_bytes} B Base64).")
            return True, b64_bytes, b64_str
        except Exception as e:
            self._log_rate_limited("manual_photo", f"Gagal unggah foto manual ke Firestore: {e}")
            return False, 0, ""

    def publish_manual_photo(self, frame_bgr, umur_s: float, flash_dipakai: bool) -> tuple[bool, int]:
        """Mengunggah foto manual (<= 50 KB) ke dokumen sistem/foto_terbaru."""
        ok, b64_bytes, _ = self._encode_and_publish_manual_photo(
            frame_bgr, umur_s=umur_s, flash_dipakai=flash_dipakai
        )
        return ok, b64_bytes

    def _put_upload_nonblocking(self, item: tuple[str, dict[str, Any]]) -> None:
        try:
            self._upload_queue.put_nowait(item)
        except queue.Full:
            try:
                self._upload_queue.get_nowait()
                self._upload_queue.put_nowait(item)
            except queue.Empty:
                pass
            self._log_rate_limited("queue_full", "Antrean unggah Firebase penuh; item terlama dilewati.")

    def _upload_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                kind, data = self._upload_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            if self.db is None:
                continue

            if kind == "event":
                self._handle_upload_event(data)
            elif kind == "false_alarm":
                self._handle_upload_false_alarm(data)

    def _handle_upload_event(self, data: dict[str, Any]) -> None:
        payload = dict(data.get("payload") or {})
        frame = data.get("frame")
        event_id = int(payload.get("event_id", 0))
        b64_str, raw_bytes, b64_bytes = kompres_thumbnail_base64(
            frame, target_bytes=self.thumbnail_target_bytes
        )
        payload["thumbnail_base64"] = b64_str
        payload["thumbnail_bytes"] = raw_bytes
        payload["thumbnail_b64_bytes"] = b64_bytes
        payload.setdefault("false_alarm", False)
        payload.setdefault("false_alarm_at", None)
        payload.setdefault("created_at_ms", int(time.time() * 1000))
        if firestore is not None:
            payload["created_at"] = firestore.SERVER_TIMESTAMP

        try:
            self.db.collection(COLLECTION_RIWAYAT).document(str(event_id)).set(payload)
            self.log(
                "FIREBASE",
                f"Riwayat #{event_id} tersimpan ke Firestore "
                f"(thumb={raw_bytes} B JPEG / {b64_bytes} B Base64).",
            )
        except Exception as e:
            self._log_rate_limited("event_upload", f"Gagal simpan riwayat #{event_id} ke Firestore: {e}")

    def _handle_upload_false_alarm(self, data: dict[str, Any]) -> None:
        event_id = int(data["event_id"])
        false_alarm_at = data.get("false_alarm_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            self.db.collection(COLLECTION_RIWAYAT).document(str(event_id)).set(
                {
                    "false_alarm": True,
                    "false_alarm_at": false_alarm_at,
                },
                merge=True,
            )
            self.log("FIREBASE", f"Status alarm palsu #{event_id} diperbarui di Firestore.")
        except Exception as e:
            self._log_rate_limited("false_alarm_upload", f"Gagal update alarm palsu #{event_id}: {e}")

    def _enqueue_command_id(self, cmd_id: str) -> None:
        if not cmd_id:
            return
        with self._inflight_lock:
            if cmd_id in self._inflight_cmd_ids:
                return
            self._inflight_cmd_ids.add(cmd_id)
        try:
            self._cmd_queue.put_nowait(cmd_id)
        except queue.Full:
            with self._inflight_lock:
                self._inflight_cmd_ids.discard(cmd_id)
            self._log_rate_limited("cmd_queue_full", "Antrean perintah Firebase penuh.")

    def _command_watch_loop(self) -> None:
        query = self.db.collection(COLLECTION_PERINTAH)
        if FieldFilter is not None:
            query = query.where(filter=FieldFilter("status", "==", "pending"))
        else:
            query = query.where("status", "==", "pending")

        def _on_snapshot(col_snapshot, changes, read_time) -> None:
            for change in changes:
                if getattr(change.type, "name", str(change.type)) in ("ADDED", "MODIFIED"):
                    self._enqueue_command_id(change.document.id)

        while not self.stop_event.is_set():
            try:
                self._watch = query.on_snapshot(_on_snapshot)
                while not self.stop_event.is_set() and getattr(self._watch, "is_active", False):
                    self.stop_event.wait(2.0)
                if self.stop_event.is_set():
                    break
                self._log_rate_limited("watch_inactive", "Listener perintah Firestore terputus; mencoba sambung ulang...")
            except Exception as e:
                self._log_rate_limited("watch_err", f"Error listener perintah Firestore: {e}")
            finally:
                if self._watch is not None:
                    try:
                        self._watch.unsubscribe()
                    except Exception as e:
                        self._log_rate_limited("watch_unsub", f"Info unsubscribe watch: {e}")
                    self._watch = None

            if not self.stop_event.is_set():
                self.stop_event.wait(5.0)

    def _command_worker_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                cmd_id = self._cmd_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            try:
                self.proses_perintah_doc(cmd_id)
            finally:
                with self._inflight_lock:
                    self._inflight_cmd_ids.discard(cmd_id)

    def proses_perintah_doc(self, cmd_id: str) -> str:
        """Memproses satu dokumen perintah lewat transaksi (sekali jalan, abaikan > 30s)."""
        if self.db is None or self.command_handler is None:
            return "disabled"

        cmd_ref = self.db.collection(COLLECTION_PERINTAH).document(cmd_id)
        try:
            outcome, data, age_s = klaim_perintah_transaksi(
                self.db,
                cmd_ref,
                max_age_s=self.command_max_age_s,
            )
        except Exception as e:
            self._log_rate_limited("cmd_claim", f"Gagal transaksi klaim perintah {cmd_id}: {e}")
            return "error"

        if outcome == "pending_ts":
            # Tunggu snapshot berikutnya saat server timestamp sudah terisi
            return "pending_ts"
        if outcome == "expired":
            self.log("FIREBASE", f"Perintah {cmd_id} ({(data or {}).get('command', '?')}) diabaikan ({age_s:.1f}s > 30s).")
            return "expired"
        if outcome != "claimed" or data is None:
            return outcome

        cmd = str(data.get("command", "")).strip()
        arg = str(data.get("arg", "") or "").strip()
        self.log("FIREBASE", f"Menjalankan perintah aplikasi [{cmd_id}]: {cmd} {arg}".strip())

        ok = False
        msg = "Gagal menjalankan perintah."
        extra: dict[str, Any] = {}
        try:
            ok, msg, extra = self.command_handler(cmd, arg)
        except Exception as e:
            ok = False
            msg = f"Error eksekusi perintah: {e}"
            self.log("FIREBASE", f"Error saat jalankan perintah {cmd_id}: {e}")

        photo_b64 = ""
        if ok and extra.get("frame") is not None:
            ok_photo, _, photo_b64 = self._encode_and_publish_manual_photo(
                extra["frame"],
                umur_s=float(extra.get("umur", 0.0)),
                flash_dipakai=bool(extra.get("pakai_flash_sebentar", False)),
            )
            if not ok_photo:
                ok = False
                msg = "Foto diambil, tetapi gagal mengunggah ke Firestore."

        ts_sentinel = firestore.SERVER_TIMESTAMP if firestore is not None else None
        update_payload: dict[str, Any] = {
            "status": "success" if ok else "failed",
            "result_message": msg,
            "processed_at_ms": int(time.time() * 1000),
        }
        if ok and photo_b64:
            update_payload["thumbnail_base64"] = photo_b64
        if ts_sentinel is not None:
            update_payload["processed_at"] = ts_sentinel

        try:
            cmd_ref.update(update_payload)
        except Exception as e:
            self._log_rate_limited("cmd_finish", f"Gagal menulis hasil perintah {cmd_id}: {e}")
        return "success" if ok else "failed"

    def shutdown(self) -> None:
        """Menutup listener dan menandai python_online=False saat program berhenti normal."""
        if self._watch is not None:
            try:
                self._watch.unsubscribe()
            except Exception as e:
                self._log_rate_limited("watch_close", f"Info penutupan watch: {e}")
            self._watch = None

        if self.db is not None and self._started:
            try:
                payload: dict[str, Any] = {
                    "python_online": False,
                    "last_heartbeat_ms": int(time.time() * 1000),
                }
                if firestore is not None:
                    payload["updated_at"] = firestore.SERVER_TIMESTAMP
                self.db.collection(COLLECTION_SISTEM).document(DOC_STATUS).set(payload, merge=True)
            except Exception as e:
                self._log_rate_limited("shutdown", f"Gagal update status offline saat keluar: {e}")
