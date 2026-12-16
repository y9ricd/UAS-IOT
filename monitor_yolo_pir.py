import argparse
from dataclasses import dataclass, field
import json
import math
import os
import re
import shutil
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime

import cv2
import numpy as np
import requests
from ultralytics import YOLO

from firebase_sync import FirebaseSyncManager


def log_sistem(kategori: str, pesan: str) -> None:
    """Mencetak log berjam [HH:MM:SS] [KATEGORI] pesan ke terminal."""
    jam = datetime.now().strftime("%H:%M:%S")
    print(f"[{jam}] [{kategori}] {pesan}")


# ================= PEMUAT FILE .ENV =================
def muat_env_file(env_path: str) -> None:
    """Memuat variabel konfigurasi dari file .env ke os.environ tanpa menimpa env yang sudah ada."""
    try:
        from dotenv import load_dotenv
        load_dotenv(env_path)
        return
    except ImportError:
        pass

    if not os.path.exists(env_path):
        return

    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except OSError as e:
        print(f"[KONFIG] Gagal membaca file .env ({env_path}): {e}")


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
muat_env_file(os.path.join(BASE_DIR, ".env"))

# ================= KONFIGURASI =================
ESP32_IP = os.getenv("ESP32_IP", "").strip()
ESP32_BASE_URL = os.getenv("ESP32_BASE_URL", "").strip().rstrip("/")
ESP32_STREAM_URL = os.getenv("ESP32_STREAM_URL", "").strip()
HEADLESS_MODE = os.getenv("HEADLESS", "false").strip().lower() in ("1", "true", "yes", "on")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("CHAT_ID", "").strip()


def get_esp32_base_url() -> str:
    """Mengembalikan base URL API ESP32 (mendukung IP lokal atau URL tunnel HTTPS)."""
    if ESP32_BASE_URL:
        return ESP32_BASE_URL
    return f"http://{ESP32_IP}"


def get_esp32_stream_url() -> str:
    """Mengembalikan URL stream MJPEG ESP32 (mendukung Port 81 lokal atau URL tunnel)."""
    if ESP32_STREAM_URL:
        return ESP32_STREAM_URL
    if ESP32_BASE_URL:
        return f"{ESP32_BASE_URL}/stream"
    return f"http://{ESP32_IP}:81/stream"
FIREBASE_ENABLED = os.getenv("FIREBASE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
_RAW_FIREBASE_CRED = os.getenv("FIREBASE_CRED_PATH", "serviceAccountKey.json").strip() or "serviceAccountKey.json"
FIREBASE_CRED_PATH = _RAW_FIREBASE_CRED if os.path.isabs(_RAW_FIREBASE_CRED) else os.path.join(BASE_DIR, _RAW_FIREBASE_CRED)

POSE_MODEL_PATH = os.getenv("POSE_MODEL_PATH", os.path.join(BASE_DIR, "yolov8n-pose.pt")).strip()
MODEL_PATH = POSE_MODEL_PATH  # Gunakan yolov8n-pose.pt sebagai satu-satunya detektor manusia
CONF_THRESH = float(os.getenv("CONF_THRESH", "0.45"))
IMG_SZ = int(os.getenv("IMG_SZ", "640"))
COOLDOWN_S = float(os.getenv("COOLDOWN_S", "5.0"))
USE_PIR_FUSION = os.getenv("USE_PIR_FUSION", "true").strip().lower() in ("1", "true", "yes", "on")

POSE_MIN_KEYPOINTS = int(os.getenv("POSE_MIN_KEYPOINTS", "5"))
POSE_KEYPOINT_CONF = float(os.getenv("POSE_KEYPOINT_CONF", "0.50"))
MOVEMENT_MIN_PX = 16.0          # Perpindahan minimal (piksel) agar tidak lolos karena getaran kotak
MOVEMENT_DIAG_RATIO = 0.06      # Atau >= 6% diagonal kotak
_RAW_DATA_DIR = os.getenv("DATA_DIR", "").strip()
DATA_DIR = (
    (_RAW_DATA_DIR if os.path.isabs(_RAW_DATA_DIR) else os.path.join(BASE_DIR, _RAW_DATA_DIR))
    if _RAW_DATA_DIR
    else BASE_DIR
)
TEST_FRAME_DIR = os.path.join(DATA_DIR, "frame_uji")
SETTINGS_FILE = os.path.join(DATA_DIR, "pengaturan_sistem.json")
DB_PATH = os.path.join(DATA_DIR, "riwayat_keamanan.db")
HISTORY_PHOTO_DIR = os.path.join(DATA_DIR, "foto_riwayat")
FALSE_ALARM_DIR = os.path.join(DATA_DIR, "evaluasi_alarm_palsu")

MAX_FRAME_AGE_S = 3.0
CONNECTION_LOSS_ALERT_S = 30.0  # Beri tahu jika ESP32/kamera putus > 30 detik
DAILY_RECAP_HOUR = 21           # Rekap otomatis pukul 21:00
VALID_FRAME_MIN_HITS = 3
VALID_FRAME_WINDOW = 5

REAPPEAR_GRACE_S = 10.0         # Orang hilang < 10 detik dianggap orang yang sama
PIR_TOLERANCE_S = 5.0           # Mode PIR+YOLO butuh PIR aktif dalam 5 detik terakhir
FLASH_WARMUP_S = 0.7            # Jeda stabilisasi kamera setelah flash menyala
FLASH_PIR_COOLDOWN_S = 10.0     # Jeda minimal 10 detik antar flash otomatis dari PIR
FLASH_PIR_DURATION_MS = 2800    # Durasi flash sebentar saat PIR baru aktif agar YOLO bisa melihat
FOTO_FLASH_PULSE_MS = 1600      # Durasi maksimal pulsa flash sementara untuk perintah /foto
SENSOR_POLL_INTERVAL_S = 0.20   # Interval baca /status ESP32 (detik)

# Pola buzzer otomatis saat PIR + YOLO deteksi orang pertama kali: total 2 detik (0.7s ON, 0.6s OFF, 0.7s ON)
ALERT_BUZZER_N = 2
ALERT_BUZZER_ON_MS = 700
ALERT_BUZZER_OFF_MS = 600

# Pola buzzer tes manual (/buzzer Telegram & tombol [b]): 3 kali pendek (100ms ON, 100ms OFF)
MANUAL_BUZZER_N = 3
MANUAL_BUZZER_ON_MS = 100
MANUAL_BUZZER_OFF_MS = 100

# ================= VARIABEL GLOBAL =================
sensor_state = {
    "pir": False,
    "pir_raw": False,
    "flash": False,
    "flash_mode": "auto",
    "flash_reason": "IDLE",
    "flash_on_ms": 0,
    "uptime_ms": 0,
    "status_rx_ts": 0.0,
    "rssi": 0,
    "online": False,
}
runtime_state = {
    "fps": 0.0,
    "frame_age": None,
    "person_valid": False,
    "person_count": 0,
    "video_mode": "Menghubungkan...",
}
state_lock = threading.Lock()
stop_event = threading.Event()
manual_flash_override = False

TELEGRAM_KEYBOARD = {
    "keyboard": [
        [{"text": "/foto"}, {"text": "/status"}, {"text": "/riwayat"}],
        [{"text": "/flash_on"}, {"text": "/flash_off"}, {"text": "/flash_auto"}],
        [{"text": "/aktif"}, {"text": "/nonaktif"}, {"text": "/rekap"}],
        [{"text": "/buzzer"}, {"text": "/mode"}, {"text": "/bantuan"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

TELEGRAM_COMMANDS = [
    {"command": "foto", "description": "Ambil dan kirim foto terbaru (pakai flash)"},
    {"command": "status", "description": "Cek status sistem, PIR, YOLO, flash, jadwal"},
    {"command": "aktif", "description": "Aktifkan pemantauan otomatis"},
    {"command": "nonaktif", "description": "Nonaktifkan pemantauan otomatis (manual tetap jalan)"},
    {"command": "jadwal", "description": "Atur jadwal aktif (HH:MM-HH:MM atau off)"},
    {"command": "riwayat", "description": "Lihat riwayat deteksi terakhir"},
    {"command": "rekap", "description": "Lihat rekap kejadian hari ini"},
    {"command": "flash_on", "description": "Nyalakan LED flash secara manual"},
    {"command": "flash_off", "description": "Matikan LED flash secara manual"},
    {"command": "flash_auto", "description": "Kembalikan LED flash ke mode otomatis (PIR + YOLO)"},
    {"command": "buzzer", "description": "Tes bunyi buzzer 3 kali pendek pada ESP32-CAM"},
    {"command": "mode", "description": "Ganti mode deteksi (PIR+YOLO / YOLO Only)"},
    {"command": "bantuan", "description": "Tampilkan daftar perintah dan keyboard"},
]


# ================= VALIDASI POSE, GERAK, DAN STATUS PER ID =================
KPT_HEAD_IDS = (0, 1, 2, 3, 4)
KPT_SHOULDER_IDS = (5, 6)
KPT_HIP_IDS = (11, 12)
KPT_UPPER_BODY_IDS = (0, 5, 6, 7, 8, 9, 10)


def evaluasi_pose_manusia(
    bbox: tuple[float, float, float, float],
    kpts_xy,
    kpts_conf,
    min_kpt_conf: float = POSE_KEYPOINT_CONF,
    min_total_pts: int = POSE_MIN_KEYPOINTS,
) -> tuple[bool, str, dict]:
    """Memvalidasi apakah titik tubuh pose meyakinkan sebagai manusia dan berstruktur wajar."""
    if kpts_conf is None or kpts_xy is None:
        return False, "titik tubuh tidak terbaca", {"total": 0, "bahu": 0, "pinggul": 0}

    confs = [float(c) for c in kpts_conf]
    total_pts = sum(1 for c in confs if c >= min_kpt_conf)
    sh_cnt = sum(1 for idx in KPT_SHOULDER_IDS if idx < len(confs) and confs[idx] >= min_kpt_conf)
    hip_cnt = sum(1 for idx in KPT_HIP_IDS if idx < len(confs) and confs[idx] >= min_kpt_conf)

    head_ys = [float(kpts_xy[idx][1]) for idx in KPT_HEAD_IDS if idx < len(confs) and confs[idx] >= min_kpt_conf]
    sh_ys = [float(kpts_xy[idx][1]) for idx in KPT_SHOULDER_IDS if idx < len(confs) and confs[idx] >= min_kpt_conf]
    hip_ys = [float(kpts_xy[idx][1]) for idx in KPT_HIP_IDS if idx < len(confs) and confs[idx] >= min_kpt_conf]

    head_y = (sum(head_ys) / len(head_ys)) if head_ys else None
    sh_y = (sum(sh_ys) / len(sh_ys)) if sh_ys else None
    hip_y = (sum(hip_ys) / len(hip_ys)) if hip_ys else None

    summary = {
        "total": total_pts,
        "bahu": sh_cnt,
        "pinggul": hip_cnt,
        "head_y": head_y,
        "sh_y": sh_y,
        "hip_y": hip_y,
    }

    has_torso = (sh_cnt >= 2) or (sh_cnt >= 1 and hip_cnt >= 1)
    if total_pts < min_total_pts or not has_torso:
        return False, f"pose kurang (titik {total_pts}/{min_total_pts}, b={sh_cnt}, p={hip_cnt})", summary

    box_h = max(1.0, float(bbox[3]) - float(bbox[1]))
    # Longgarkan sedikit untuk orang duduk atau membungkuk
    if head_y is not None and sh_y is not None and head_y > sh_y + (0.08 * box_h):
        return False, "susunan tidak wajar (kepala di bawah bahu)", summary
    if sh_y is not None and hip_y is not None and sh_y > hip_y + (0.05 * box_h):
        return False, "susunan tidak wajar (bahu di bawah pinggul)", summary

    return True, "pose OK", summary


def _bbox_iou(box_a: tuple[float, float, float, float], box_b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def _bbox_center_diag(box: tuple[float, float, float, float]) -> tuple[float, float, float]:
    x1, y1, x2, y2 = box
    cx = (x1 + x2) * 0.5
    cy = (y1 + y2) * 0.5
    diag = math.hypot(max(0.0, x2 - x1), max(0.0, y2 - y1))
    return cx, cy, diag


def _centroid_upper_body(kpts_xy, kpts_conf, min_kpt_conf: float = POSE_KEYPOINT_CONF) -> tuple[float, float] | None:
    if kpts_xy is None or kpts_conf is None:
        return None
    pts = [
        (float(kpts_xy[i][0]), float(kpts_xy[i][1]))
        for i in KPT_UPPER_BODY_IDS
        if i < len(kpts_conf) and float(kpts_conf[i]) >= min_kpt_conf
    ]
    if not pts:
        return None
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


@dataclass
class TrackedPerson:
    logical_id: int
    track_ids: set[int] = field(default_factory=set)
    last_bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    last_conf: float = 0.0
    last_seen_ts: float = 0.0
    pose_history: deque[int] = field(default_factory=lambda: deque(maxlen=VALID_FRAME_WINDOW))
    anchor_cx: float = 0.0
    anchor_cy: float = 0.0
    ema_cx: float = 0.0
    ema_cy: float = 0.0
    anchor_kpt_xy: tuple[float, float] | None = None
    ema_kpt_xy: tuple[float, float] | None = None
    observations: int = 0
    has_moved: bool = False
    max_move_px: float = 0.0
    status: str = "CALON"  # CALON | VALID | SUDAH DILAPORKAN
    reason: str = "CALON: baru terdeteksi"


@dataclass
class BoxDisplayInfo:
    track_id: int
    logical_id: int
    bbox: tuple[float, float, float, float]
    conf: float
    status: str
    reason: str
    pose_summary: dict = field(default_factory=dict)


@dataclass
class DetectionAlertEvent:
    logical_ids: list[int]
    person_count: int
    max_conf: float
    avg_conf: float
    fusion_mode: bool
    pir_active: bool
    timestamp_dt: datetime
    annotated_boxes: list[BoxDisplayInfo]


@dataclass
class AnalysisResult:
    boxes: list[BoxDisplayInfo]
    valid_person_count: int
    alert_event: DetectionAlertEvent | None
    pir_within_window: bool


class PersonIdentityManager:
    """Menjaga identitas, riwayat pose 3/5, dan status gerak tiap ID (< 10s atau ganti ID tetap sama)."""

    def __init__(
        self,
        grace_s: float = REAPPEAR_GRACE_S,
        min_move_px: float = MOVEMENT_MIN_PX,
        move_diag_ratio: float = MOVEMENT_DIAG_RATIO,
    ):
        self.grace_s = grace_s
        self.min_move_px = min_move_px
        self.move_diag_ratio = move_diag_ratio
        self.persons: list[TrackedPerson] = []
        self._next_logical_id = 1

    def purge_expired(self, now: float) -> None:
        self.persons = [p for p in self.persons if (now - p.last_seen_ts) < self.grace_s]

    def _update_motion(
        self,
        person: TrackedPerson,
        bbox: tuple[float, float, float, float],
        kpt_centroid: tuple[float, float] | None,
    ) -> None:
        cx, cy, diag = _bbox_center_diag(bbox)
        person.observations += 1
        if person.observations == 1:
            person.anchor_cx, person.anchor_cy = cx, cy
            person.ema_cx, person.ema_cy = cx, cy
            if kpt_centroid is not None:
                person.anchor_kpt_xy = kpt_centroid
                person.ema_kpt_xy = kpt_centroid
            return

        alpha = 0.45
        person.ema_cx = alpha * cx + (1.0 - alpha) * person.ema_cx
        person.ema_cy = alpha * cy + (1.0 - alpha) * person.ema_cy
        box_shift = math.hypot(person.ema_cx - person.anchor_cx, person.ema_cy - person.anchor_cy)

        kpt_shift = 0.0
        if kpt_centroid is not None:
            if person.anchor_kpt_xy is None or person.ema_kpt_xy is None:
                person.anchor_kpt_xy = kpt_centroid
                person.ema_kpt_xy = kpt_centroid
            else:
                kx = alpha * kpt_centroid[0] + (1.0 - alpha) * person.ema_kpt_xy[0]
                ky = alpha * kpt_centroid[1] + (1.0 - alpha) * person.ema_kpt_xy[1]
                person.ema_kpt_xy = (kx, ky)
                kpt_shift = math.hypot(kx - person.anchor_kpt_xy[0], ky - person.anchor_kpt_xy[1])

        person.max_move_px = max(person.max_move_px, box_shift, kpt_shift)
        thresh = max(self.min_move_px, self.move_diag_ratio * diag)
        if person.observations >= 2 and person.max_move_px >= thresh:
            person.has_moved = True

    def update(
        self,
        candidates: list[dict],
        now: float,
    ) -> list[tuple[TrackedPerson, dict]]:
        """Memperbarui identitas dan mengembalikan daftar pasangan (TrackedPerson, kandidat)."""
        self.purge_expired(now)
        if not candidates:
            return []

        matched_persons: list[TrackedPerson | None] = [None] * len(candidates)
        used_person_indices: set[int] = set()

        # 1. Cocokkan berdasarkan track_id yang sama
        for det_idx, cand in enumerate(candidates):
            tid = cand["track_id"]
            if tid == -1:
                continue
            for p_idx, person in enumerate(self.persons):
                if p_idx in used_person_indices:
                    continue
                if tid in person.track_ids:
                    matched_persons[det_idx] = person
                    used_person_indices.add(p_idx)
                    break

        # 2. Cocokkan ID baru/hilang sementara berdasarkan IoU atau kedekatan posisi
        for det_idx, cand in enumerate(candidates):
            if matched_persons[det_idx] is not None:
                continue
            bbox = cand["bbox"]
            cx1, cy1, diag1 = _bbox_center_diag(bbox)
            best_idx = -1
            best_score = -1e9

            for p_idx, person in enumerate(self.persons):
                if p_idx in used_person_indices:
                    continue
                iou = _bbox_iou(bbox, person.last_bbox)
                cx2, cy2, diag2 = _bbox_center_diag(person.last_bbox)
                dist = math.hypot(cx1 - cx2, cy1 - cy2)
                max_dist = max(0.75 * max(diag1, diag2), 90.0)
                if iou >= 0.20 or dist <= max_dist:
                    score = iou * 1000.0 - dist
                    if score > best_score:
                        best_score = score
                        best_idx = p_idx

            if best_idx != -1:
                matched_persons[det_idx] = self.persons[best_idx]
                used_person_indices.add(best_idx)

        # 3. Buat atau perbarui TrackedPerson
        results: list[tuple[TrackedPerson, dict]] = []
        for det_idx, cand in enumerate(candidates):
            tid = cand["track_id"]
            bbox = cand["bbox"]
            conf = cand["conf"]
            person = matched_persons[det_idx]
            if person is None:
                tids = {tid} if tid != -1 else set()
                person = TrackedPerson(
                    logical_id=self._next_logical_id,
                    track_ids=tids,
                    last_bbox=bbox,
                    last_conf=conf,
                    last_seen_ts=now,
                )
                self._next_logical_id += 1
                self.persons.append(person)
            else:
                if tid != -1:
                    person.track_ids.add(tid)
                person.last_bbox = bbox
                person.last_conf = conf
                person.last_seen_ts = now

            self._update_motion(person, bbox, cand.get("kpt_centroid"))
            person.pose_history.append(1 if cand["pose_ok"] else 0)

            # Status per ID: CALON -> VALID -> SUDAH DILAPORKAN
            # Orang yang sudah VALID tetap VALID walau diam
            if person.status == "CALON":
                hits = sum(person.pose_history)
                if cand["pose_ok"] and hits >= VALID_FRAME_MIN_HITS and person.has_moved:
                    person.status = "VALID"
                    person.reason = "VALID"
                elif not cand["pose_ok"]:
                    person.reason = f"CALON: {cand['pose_reason']}"
                elif hits < VALID_FRAME_MIN_HITS:
                    person.reason = f"CALON: frame {hits}/{VALID_FRAME_MIN_HITS}"
                else:
                    person.reason = "CALON: belum bergerak"

            results.append((person, cand))

        return results


class PosePersonAnalyzer:
    """Alur analisis tunggal berbasis yolov8n-pose (terpisah dari Telegram, penyimpanan, dan tampilan)."""

    def __init__(
        self,
        grace_s: float = REAPPEAR_GRACE_S,
        pir_tolerance_s: float = PIR_TOLERANCE_S,
        min_kpt_conf: float = POSE_KEYPOINT_CONF,
        min_total_pts: int = POSE_MIN_KEYPOINTS,
    ):
        self.identity_mgr = PersonIdentityManager(grace_s=grace_s)
        self.pir_tolerance_s = pir_tolerance_s
        self.min_kpt_conf = min_kpt_conf
        self.min_total_pts = min_total_pts
        self.last_pir_active_ts = 0.0

    def extract_candidates(self, r0) -> list[dict]:
        """Mengubah hasil inferensi yolov8n-pose menjadi kandidat terstruktur."""
        candidates: list[dict] = []
        if r0 is None or r0.boxes is None or len(r0.boxes) == 0:
            return candidates

        coords = r0.boxes.xyxy.cpu().numpy()
        confs = r0.boxes.conf.cpu().numpy()
        ids = r0.boxes.id.int().cpu().tolist() if r0.boxes.id is not None else [-1] * len(r0.boxes)

        has_kpts = r0.keypoints is not None and r0.keypoints.xy is not None and r0.keypoints.conf is not None
        kpts_xy_all = r0.keypoints.xy.cpu().numpy() if has_kpts else [None] * len(r0.boxes)
        kpts_c_all = r0.keypoints.conf.cpu().numpy() if has_kpts else [None] * len(r0.boxes)

        for (x1, y1, x2, y2), conf, tid, kxy, kc in zip(coords, confs, ids, kpts_xy_all, kpts_c_all):
            bbox = (float(x1), float(y1), float(x2), float(y2))
            pose_ok, pose_reason, pose_summary = evaluasi_pose_manusia(
                bbox,
                kxy,
                kc,
                min_kpt_conf=self.min_kpt_conf,
                min_total_pts=self.min_total_pts,
            )
            kpt_centroid = _centroid_upper_body(kxy, kc, min_kpt_conf=self.min_kpt_conf)
            candidates.append(
                {
                    "track_id": int(tid),
                    "bbox": bbox,
                    "conf": float(conf),
                    "pose_ok": pose_ok,
                    "pose_reason": pose_reason,
                    "pose_summary": pose_summary,
                    "kpt_centroid": kpt_centroid,
                }
            )
        return candidates

    def process_candidates(
        self,
        candidates: list[dict],
        now: float,
        pir_active: bool,
        fusion_mode: bool,
        allow_alerts: bool = True,
        now_dt: datetime | None = None,
    ) -> AnalysisResult:
        """Memproses kandidat per ID menjadi status CALON/VALID/SUDAH DILAPORKAN dan event peringatan."""
        if pir_active:
            self.last_pir_active_ts = now

        pir_within_window = pir_active or (
            self.last_pir_active_ts > 0.0 and (now - self.last_pir_active_ts) <= self.pir_tolerance_s
        )

        matched = self.identity_mgr.update(candidates, now)
        newly_reportable: list[TrackedPerson] = []
        valid_count = 0

        for person, _ in matched:
            if person.status in ("VALID", "SUDAH DILAPORKAN"):
                valid_count += 1
            if allow_alerts and person.status == "VALID":
                if (not fusion_mode) or pir_within_window:
                    newly_reportable.append(person)

        alert_event: DetectionAlertEvent | None = None
        if newly_reportable:
            for person in newly_reportable:
                person.status = "SUDAH DILAPORKAN"
                person.reason = "SUDAH DILAPORKAN"

        display_boxes: list[BoxDisplayInfo] = []
        reported_boxes: list[BoxDisplayInfo] = []
        for person, cand in matched:
            disp_reason = person.reason
            if person.status == "VALID" and fusion_mode and not pir_within_window:
                disp_reason = "VALID: tunggu PIR"
            info = BoxDisplayInfo(
                track_id=cand["track_id"],
                logical_id=person.logical_id,
                bbox=cand["bbox"],
                conf=cand["conf"],
                status=person.status,
                reason=disp_reason,
                pose_summary=cand["pose_summary"],
            )
            display_boxes.append(info)
            if person.status in ("VALID", "SUDAH DILAPORKAN"):
                reported_boxes.append(info)

        if newly_reportable:
            confs = [p.last_conf for p in newly_reportable]
            alert_event = DetectionAlertEvent(
                logical_ids=[p.logical_id for p in newly_reportable],
                person_count=len(newly_reportable),
                max_conf=max(confs) if confs else 0.0,
                avg_conf=(sum(confs) / len(confs)) if confs else 0.0,
                fusion_mode=fusion_mode,
                pir_active=pir_active,
                timestamp_dt=now_dt or datetime.now(),
                annotated_boxes=reported_boxes,
            )

        return AnalysisResult(
            boxes=display_boxes,
            valid_person_count=valid_count,
            alert_event=alert_event,
            pir_within_window=pir_within_window,
        )


class PirFlashCooldownController:
    """Menyalakan flash sebentar saat PIR baru aktif (ruangan gelap) dengan jeda minimal 10 detik."""

    def __init__(self, cooldown_s: float = FLASH_PIR_COOLDOWN_S):
        self.cooldown_s = cooldown_s
        self.prev_pir_active = False
        self.last_flash_ts = -1e9

    def update(
        self,
        now: float,
        pir_active: bool,
        flash_on: bool,
        manual_flash: bool,
        otomatis_aktif: bool,
    ) -> bool:
        rising_edge = pir_active and not self.prev_pir_active
        self.prev_pir_active = pir_active
        if not otomatis_aktif or manual_flash or flash_on:
            return False
        if rising_edge and (now - self.last_flash_ts) >= self.cooldown_s:
            self.last_flash_ts = now
            return True
        return False


# ================= PENGATURAN JADWAL, KONEKSI, DAN RIWAYAT SQLITE =================
def parse_jadwal_str(text: str) -> str | None:
    """Memvalidasi format jadwal HH:MM-HH:MM (mengembalikan None jika tidak valid)."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", text or "")
    if not m:
        return None
    sh, sm, eh, em = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return None
    if sh * 60 + sm == eh * 60 + em:
        return None
    return f"{sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"


def waktu_dalam_jadwal(now_dt: datetime, jadwal: str | None) -> bool:
    """Mengecek apakah waktu saat ini masuk dalam rentang jadwal (mendukung lewat tengah malam)."""
    if not jadwal:
        return True
    parsed = parse_jadwal_str(jadwal)
    if not parsed:
        return True
    bagian = parsed.split("-")
    sh, sm = (int(x) for x in bagian[0].split(":"))
    eh, em = (int(x) for x in bagian[1].split(":"))
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    cur_m = now_dt.hour * 60 + now_dt.minute
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


class SystemSettingsManager:
    """Menyimpan dan memuat pengaturan /aktif, /nonaktif, /jadwal, dan tanggal rekap terakhir."""

    def __init__(self, path: str = SETTINGS_FILE):
        self.path = path
        self.lock = threading.Lock()
        self.sistem_aktif = True
        self.jadwal: str | None = None
        self.last_auto_recap_date = ""
        self.load()

    def load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            with self.lock:
                self.sistem_aktif = bool(data.get("sistem_aktif", True))
                raw_jadwal = data.get("jadwal")
                self.jadwal = parse_jadwal_str(raw_jadwal) if isinstance(raw_jadwal, str) else None
                self.last_auto_recap_date = str(data.get("last_auto_recap_date", ""))
        except (OSError, ValueError, TypeError) as e:
            log_sistem("KONFIG", f"Gagal memuat pengaturan ({self.path}): {e}")

    def _save_locked(self) -> None:
        payload = {
            "sistem_aktif": self.sistem_aktif,
            "jadwal": self.jadwal,
            "last_auto_recap_date": self.last_auto_recap_date,
        }
        tmp_path = f"{self.path}.tmp"
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, self.path)
        except OSError as e:
            log_sistem("KONFIG", f"Gagal menyimpan pengaturan ({self.path}): {e}")

    def set_aktif(self, aktif: bool) -> None:
        with self.lock:
            self.sistem_aktif = bool(aktif)
            self._save_locked()

    def set_jadwal(self, jadwal: str | None) -> None:
        with self.lock:
            self.jadwal = jadwal
            self._save_locked()

    def get_snapshot(self) -> dict:
        with self.lock:
            return {
                "sistem_aktif": self.sistem_aktif,
                "jadwal": self.jadwal,
                "last_auto_recap_date": self.last_auto_recap_date,
            }

    def apakah_otomatis_aktif(self, now_dt: datetime | None = None) -> tuple[bool, str]:
        now_dt = now_dt or datetime.now()
        with self.lock:
            aktif = self.sistem_aktif
            jadwal = self.jadwal
        if not aktif:
            return False, "Nonaktif (/nonaktif)"
        if jadwal and not waktu_dalam_jadwal(now_dt, jadwal):
            return False, f"Di luar jadwal ({jadwal})"
        if jadwal:
            return True, f"Aktif (Jadwal {jadwal})"
        return True, "Aktif (24 jam)"

    def get_last_recap_date(self) -> str:
        with self.lock:
            return self.last_auto_recap_date

    def set_last_recap_date(self, date_str: str) -> None:
        with self.lock:
            self.last_auto_recap_date = date_str
            self._save_locked()


class ConnectionMonitor:
    """Memantau keterputusan ESP32 atau kamera > 30 detik dan pemulihannya (sekali per kejadian)."""

    def __init__(self, loss_threshold_s: float = CONNECTION_LOSS_ALERT_S, init_ts: float | None = None):
        self.loss_threshold_s = loss_threshold_s
        base_ts = time.monotonic() if init_ts is None else init_ts
        self.last_healthy_ts = base_ts
        self.outage_started_ts: float | None = None
        self.alert_sent = False

    def update(self, now: float, esp_online: bool, cam_ok: bool) -> tuple[str | None, float]:
        """Mengembalikan ('DISCONNECTED' | 'RECONNECTED' | None, durasi_detik)."""
        if esp_online and cam_ok:
            self.last_healthy_ts = now
            if self.alert_sent:
                dur = max(0.0, now - (self.outage_started_ts if self.outage_started_ts is not None else now))
                self.alert_sent = False
                self.outage_started_ts = None
                return "RECONNECTED", dur
            self.outage_started_ts = None
            return None, 0.0

        if self.outage_started_ts is None:
            self.outage_started_ts = self.last_healthy_ts
        down_s = max(0.0, now - self.last_healthy_ts)
        if down_s >= self.loss_threshold_s and not self.alert_sent:
            self.alert_sent = True
            return "DISCONNECTED", down_s
        return None, down_s


class HistoryDatabase:
    """Menyimpan riwayat kejadian deteksi orang dan evaluasi alarm palsu di SQLite."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self.lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self.lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        date_str TEXT NOT NULL,
                        person_count INTEGER NOT NULL,
                        max_confidence REAL NOT NULL,
                        avg_confidence REAL NOT NULL,
                        photo_path TEXT NOT NULL,
                        raw_photo_path TEXT NOT NULL,
                        telegram_message_id INTEGER,
                        false_alarm INTEGER NOT NULL DEFAULT 0,
                        false_alarm_at TEXT
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def simpan_kejadian(
        self,
        ts_dt: datetime,
        person_count: int,
        max_conf: float,
        avg_conf: float,
        photo_path: str,
        raw_photo_path: str,
    ) -> int:
        ts_str = ts_dt.strftime("%Y-%m-%d %H:%M:%S")
        date_str = ts_dt.strftime("%Y-%m-%d")
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO events (
                        timestamp, date_str, person_count, max_confidence, avg_confidence,
                        photo_path, raw_photo_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ts_str, date_str, int(person_count), float(max_conf), float(avg_conf), photo_path, raw_photo_path),
                )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def update_telegram_message_id(self, event_id: int, message_id: int) -> None:
        with self.lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE events SET telegram_message_id = ? WHERE id = ?",
                    (int(message_id), int(event_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def ambil_riwayat_terbaru(self, limit: int = 5) -> list[dict]:
        lim = max(1, min(15, int(limit)))
        with self.lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, timestamp, person_count, max_confidence, avg_confidence,
                           photo_path, raw_photo_path, false_alarm, false_alarm_at
                    FROM events
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def ambil_rekap_harian(self, date_str: str) -> dict:
        with self.lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        COALESCE(SUM(CASE WHEN false_alarm = 0 THEN 1 ELSE 0 END), 0) AS valid_count,
                        COALESCE(SUM(CASE WHEN false_alarm = 1 THEN 1 ELSE 0 END), 0) AS false_alarm_count,
                        COALESCE(MAX(person_count), 0) AS max_persons,
                        COALESCE(AVG(max_confidence), 0.0) AS avg_conf,
                        COALESCE(MAX(max_confidence), 0.0) AS peak_conf,
                        MIN(timestamp) AS first_ts,
                        MAX(timestamp) AS last_ts
                    FROM events
                    WHERE date_str = ?
                    """,
                    (date_str,),
                ).fetchone()
                return dict(row) if row else {}
            finally:
                conn.close()

    def tandai_alarm_palsu(self, event_id: int, eval_dir: str = FALSE_ALARM_DIR) -> tuple[bool, str, dict | None]:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM events WHERE id = ?", (int(event_id),)).fetchone()
                if row is None:
                    return False, f"Kejadian #{event_id} tidak ditemukan di riwayat.", None
                ev = dict(row)
                raw_path = ev.get("raw_photo_path", "")
                saved_eval_path = ""
                if raw_path and os.path.exists(raw_path):
                    os.makedirs(eval_dir, exist_ok=True)
                    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
                    saved_eval_path = os.path.join(eval_dir, f"palsu_id{event_id}_{ts_tag}.jpg")
                    shutil.copy2(raw_path, saved_eval_path)

                conn.execute(
                    "UPDATE events SET false_alarm = 1, false_alarm_at = ? WHERE id = ?",
                    (now_str, int(event_id)),
                )
                conn.commit()
                ev["false_alarm"] = 1
                ev["false_alarm_at"] = now_str
                ev["eval_photo_path"] = saved_eval_path
                return True, f"Kejadian #{event_id} ditandai alarm palsu.", ev
            finally:
                conn.close()


settings_manager = SystemSettingsManager()
history_db = HistoryDatabase()


# ================= KELAS STREAMING ANTI-LAG & AUTO-RECONNECT =================
class ESP32CameraReader:
    """Membaca frame di thread terpisah dengan timestamp dan sambung ulang otomatis."""

    def __init__(self, ip: str, stream_url: str | None = None, capture_url: str | None = None):
        self.stream_url = stream_url or f"http://{ip}:81/stream"
        self.capture_url = capture_url or f"http://{ip}/capture"
        self.frame = None
        self.frame_ts = 0.0
        self.lock = threading.Lock()
        self.mode = "Menghubungkan..."
        self.connected = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _set_frame(self, frm) -> None:
        with self.lock:
            self.frame = frm
            self.frame_ts = time.monotonic()
            self.connected = True

    def _run_mjpeg(self) -> bool:
        """Mencoba koneksi MJPEG Port 81; return True jika sempat terhubung lalu putus."""
        self.mode = "Menghubungkan Port 81..."
        cap = cv2.VideoCapture(self.stream_url)
        start_try = time.monotonic()
        mjpeg_ok = False

        try:
            while not stop_event.is_set() and (time.monotonic() - start_try < 4.0):
                if cap.isOpened():
                    ret, frm = cap.read()
                    if ret and frm is not None:
                        self._set_frame(frm)
                        mjpeg_ok = True
                        self.mode = "MJPEG Port 81"
                        print(f"[VIDEO] Terhubung via {self.mode}")
                        break
                time.sleep(0.1)

            if not mjpeg_ok:
                return False

            last_ok = time.monotonic()
            while not stop_event.is_set():
                ret, frm = cap.read()
                if ret and frm is not None:
                    self._set_frame(frm)
                    last_ok = time.monotonic()
                else:
                    if time.monotonic() - last_ok > MAX_FRAME_AGE_S:
                        print("[VIDEO] Stream MJPEG Port 81 terputus (>3 detik tanpa frame). Menyambung ulang...")
                        self.connected = False
                        self.mode = "Reconnect Port 81..."
                        break
                    time.sleep(0.05)
            return True
        except Exception as e:
            print(f"[VIDEO] Error MJPEG Port 81: {e}")
            self.connected = False
            return mjpeg_ok
        finally:
            cap.release()

    def _run_snapshot_fallback(self) -> None:
        """Cadangan Snapshot Port 80 jika Port 81 gagal; keluar untuk mencoba reconnect jika putus lama."""
        self.mode = "Snapshot Port 80"
        print(f"[VIDEO] Port 81 tidak merespons, beralih ke {self.mode}")
        session = requests.Session()
        last_ok = time.monotonic()
        last_err_log = 0.0

        while not stop_event.is_set():
            try:
                r = session.get(self.capture_url, timeout=2.0)
                if r.status_code == 200:
                    arr = np.frombuffer(r.content, dtype=np.uint8)
                    frm = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                    if frm is not None:
                        self._set_frame(frm)
                        last_ok = time.monotonic()
                    else:
                        print("[VIDEO] Error Snapshot Port 80: gagal decode JPEG")
                else:
                    print(f"[VIDEO] Error Snapshot Port 80: HTTP {r.status_code}")
            except requests.RequestException as e:
                now = time.monotonic()
                if now - last_err_log >= 5.0:
                    print(f"[VIDEO] Error koneksi Snapshot Port 80: {e}")
                    last_err_log = now
                time.sleep(0.4)

            if time.monotonic() - last_ok > 6.0:
                print("[VIDEO] Snapshot Port 80 terputus >6 detik. Mencoba sambung ulang...")
                self.connected = False
                self.mode = "Menghubungkan ulang..."
                break

    def _run(self) -> None:
        while not stop_event.is_set():
            was_mjpeg = self._run_mjpeg()
            if stop_event.is_set():
                break
            if not was_mjpeg:
                self._run_snapshot_fallback()
            if not stop_event.is_set():
                stop_event.wait(1.0)

    def get_frame(self):
        """Mengembalikan (salinan_frame, monotonic_timestamp) atau (None, 0.0)."""
        with self.lock:
            if self.frame is None:
                return None, 0.0
            return self.frame.copy(), self.frame_ts


# ================= KOMUNIKASI ESP32 & TELEGRAM =================
def atur_flash_mode(
    mode: str,
    async_mode: bool = False,
    pulse_ms: int = FOTO_FLASH_PULSE_MS,
) -> tuple[bool, str]:
    """Mengirim perintah mode/status flash ke ESP32 ('on', 'off', 'auto', 'auto_on', 'auto_off', 'pulse', 'pulse_end')."""
    global manual_flash_override

    if mode in ("on", "off"):
        with state_lock:
            manual_flash_override = True
    elif mode == "auto":
        with state_lock:
            manual_flash_override = False

    def _send() -> tuple[bool, str]:
        params: dict[str, str | int] = {"state": mode}
        if mode == "pulse":
            params["ms"] = pulse_ms
        elif mode == "auto_on":
            params["ms"] = 10000
        try:
            res = requests.get(f"{get_esp32_base_url()}/flash", params=params, timeout=1.5)
            if res.status_code == 200:
                now_mono = time.monotonic()
                flash_resp = None
                mode_resp = mode
                try:
                    data = res.json()
                    flash_resp = bool(data.get("flash", False))
                    mode_resp = str(data.get("mode", mode))
                except ValueError:
                    pass

                with state_lock:
                    was_on = sensor_state["flash"]
                    if flash_resp is not None:
                        sensor_state["flash"] = flash_resp
                        if flash_resp and not was_on:
                            sensor_state["flash_on_ms"] = 0
                            sensor_state["status_rx_ts"] = now_mono
                        elif not flash_resp:
                            sensor_state["flash_on_ms"] = 0
                    if mode_resp in ("auto", "on", "off"):
                        sensor_state["flash_mode"] = mode_resp

                if mode == "auto":
                    return True, f"Mode Flash AUTO ({'ON' if flash_resp else 'OFF'})"
                if mode == "auto_on":
                    return True, "Flash Auto ON (siklus PIR->YOLO)"
                if mode == "auto_off":
                    return True, "Flash Auto OFF"
                if mode == "pulse":
                    return True, "Flash pulse ON sementara"
                if mode == "pulse_end":
                    return True, "Flash pulse selesai"
                return True, f"Flash {'ON' if mode == 'on' else 'OFF'}"

            msg = f"ESP32 balas HTTP {res.status_code} saat ubah flash ({mode})"
            log_sistem("ESP32", msg)
            return False, msg
        except requests.RequestException as e:
            msg = f"Error koneksi ke ESP32 saat kontrol flash ({mode}): {e}"
            log_sistem("ESP32", msg)
            return False, msg

    if async_mode:
        threading.Thread(target=_send, daemon=True).start()
        return True, f"Perintah flash ({mode}) dikirim."
    return _send()


def kontrol_flash(nyala: bool, async_mode: bool = False) -> tuple[bool, str]:
    return atur_flash_mode("on" if nyala else "off", async_mode=async_mode)


def ambil_status_esp32(session: requests.Session | None = None, timeout: float = 1.5) -> dict | None:
    """Mengambil status terbaru /status dari ESP32-CAM dan memperbarui sensor_state."""
    client = session or requests
    try:
        r = client.get(f"{get_esp32_base_url()}/status", timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            now_mono = time.monotonic()
            with state_lock:
                sensor_state["pir"] = data.get("pir", False)
                sensor_state["pir_raw"] = data.get("pir_raw", False)
                sensor_state["flash"] = data.get("flash", False)
                sensor_state["flash_mode"] = data.get("flash_mode", sensor_state["flash_mode"])
                sensor_state["flash_reason"] = data.get("flash_reason", sensor_state["flash_reason"])
                sensor_state["flash_on_ms"] = data.get("flash_on_ms", 0)
                sensor_state["uptime_ms"] = data.get("uptime_ms", 0)
                sensor_state["status_rx_ts"] = now_mono
                sensor_state["rssi"] = data.get("rssi", 0)
                sensor_state["online"] = True
            return data
        log_sistem("ESP32", f"Gagal baca /status: HTTP {r.status_code}")
    except (requests.RequestException, ValueError) as e:
        log_sistem("ESP32", f"Error baca /status: {e}")
    return None


def ambil_snapshot_esp32(session: requests.Session | None = None, timeout: float = 2.5):
    """Mengambil 1 frame JPEG segar langsung dari endpoint /capture ESP32-CAM."""
    client = session or requests
    try:
        r = client.get(f"{get_esp32_base_url()}/capture", timeout=timeout)
        if r.status_code == 200:
            arr = np.frombuffer(r.content, dtype=np.uint8)
            frm = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frm is not None:
                return frm
            log_sistem("ESP32", "Gagal decode JPEG dari /capture.")
        else:
            log_sistem("ESP32", f"/capture balas HTTP {r.status_code}")
    except requests.RequestException as e:
        log_sistem("ESP32", f"Error koneksi saat ambil /capture: {e}")
    return None


def bunyikan_buzzer(
    n: int = MANUAL_BUZZER_N,
    on_ms: int = MANUAL_BUZZER_ON_MS,
    off_ms: int = MANUAL_BUZZER_OFF_MS,
    async_mode: bool = True,
) -> tuple[bool, str]:
    def _send() -> tuple[bool, str]:
        try:
            res = requests.get(
                f"{get_esp32_base_url()}/buzzer",
                params={"n": n, "on_ms": on_ms, "off_ms": off_ms},
                timeout=1.5,
            )
            if res.status_code == 200:
                return True, f"Berhasil: buzzer bunyi {n} kali di ESP32 ({on_ms}ms/{off_ms}ms)."
            msg = f"Gagal: ESP32 balas HTTP {res.status_code} saat membunyikan buzzer."
            print(f"[ESP32] {msg}")
            return False, msg
        except requests.RequestException as e:
            msg = f"Gagal: error koneksi ke ESP32 saat membunyikan buzzer ({e})."
            print(f"[ESP32] {msg}")
            return False, msg

    if async_mode:
        threading.Thread(target=_send, daemon=True).start()
        return True, f"Perintah buzzer {n} kali diproses."
    return _send()


def telegram_sudah_dikonfigurasi() -> bool:
    if not BOT_TOKEN or "ISI_TOKEN" in BOT_TOKEN:
        return False
    if not CHAT_ID or "ISI_CHAT_ID" in CHAT_ID:
        return False
    return True


def kirim_pesan_telegram(teks: str, session: requests.Session | None = None, pakai_keyboard: bool = True) -> bool:
    if not telegram_sudah_dikonfigurasi():
        log_sistem("TELEGRAM", "BOT_TOKEN atau CHAT_ID belum diisi di .env, pesan dilewati.")
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload: dict[str, str] = {"chat_id": CHAT_ID, "text": teks}
    if pakai_keyboard:
        payload["reply_markup"] = json.dumps(TELEGRAM_KEYBOARD)
    client = session or requests
    try:
        res = client.post(url, data=payload, timeout=10)
        if res.status_code == 200:
            ringkas = teks.splitlines()[0][:60]
            log_sistem("TELEGRAM", f"Pesan terkirim: {ringkas}")
            return True
        log_sistem("TELEGRAM", f"GAGAL kirim pesan ({res.status_code}): {res.text[:150]}")
        return False
    except requests.RequestException as e:
        log_sistem("TELEGRAM", f"Error koneksi kirim pesan: {e}")
        return False


def kirim_foto_telegram(
    frame_bgr,
    caption: str,
    async_mode: bool = True,
    inline_keyboard: dict | None = None,
    on_sent=None,
) -> bool:
    def _task() -> bool:
        if not telegram_sudah_dikonfigurasi():
            log_sistem("TELEGRAM", "BOT_TOKEN atau CHAT_ID belum diisi di .env, pengiriman foto dilewati.")
            return False
        ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            log_sistem("TELEGRAM", "GAGAL encode frame ke JPEG.")
            return False
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        ringkas = caption.splitlines()[0][:60]
        log_sistem("TELEGRAM", f"Mengirim foto ke Telegram ({ringkas})...")
        markup = inline_keyboard if inline_keyboard is not None else TELEGRAM_KEYBOARD
        try:
            res = requests.post(
                url,
                data={
                    "chat_id": CHAT_ID,
                    "caption": caption,
                    "reply_markup": json.dumps(markup),
                },
                files={"photo": ("deteksi.jpg", buf.tobytes(), "image/jpeg")},
                timeout=10,
            )
            if res.status_code == 200:
                log_sistem("TELEGRAM", f"BERHASIL kirim foto ({ringkas}).")
                if on_sent is not None:
                    try:
                        msg_id = res.json().get("result", {}).get("message_id")
                        if msg_id is not None:
                            on_sent(int(msg_id))
                    except (ValueError, TypeError):
                        pass
                return True
            log_sistem("TELEGRAM", f"GAGAL kirim foto ({res.status_code}): {res.text[:150]}")
            return False
        except requests.RequestException as e:
            log_sistem("TELEGRAM", f"GAGAL kirim foto (error koneksi): {e}")
            return False

    if async_mode:
        threading.Thread(target=_task, daemon=True).start()
        return True
    return _task()


def jawab_callback_telegram(session: requests.Session, callback_id: str, text: str) -> None:
    if not telegram_sudah_dikonfigurasi():
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/answerCallbackQuery"
    try:
        session.post(
            url,
            data={"callback_query_id": callback_id, "text": text[:190], "show_alert": "false"},
            timeout=10,
        )
    except requests.RequestException as e:
        log_sistem("TELEGRAM", f"Error answerCallbackQuery: {e}")


def tandai_pesan_foto_palsu(session: requests.Session, chat_id: str, message_id: int, old_caption: str) -> None:
    if not telegram_sudah_dikonfigurasi():
        return
    new_caption = old_caption or "Peringatan Deteksi"
    if "[DITANDAI: ALARM PALSU]" not in new_caption:
        new_caption += "\n\n[DITANDAI: ALARM PALSU - Foto asli disimpan untuk evaluasi]"
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageCaption"
    try:
        session.post(
            url,
            data={
                "chat_id": chat_id,
                "message_id": str(message_id),
                "caption": new_caption[:1024],
                "reply_markup": json.dumps(
                    {"inline_keyboard": [[{"text": "Sudah ditandai: Alarm palsu", "callback_data": "noop"}]]}
                ),
            },
            timeout=10,
        )
    except requests.RequestException as e:
        log_sistem("TELEGRAM", f"Error editMessageCaption: {e}")


def set_menu_perintah_telegram(session: requests.Session) -> None:
    if not telegram_sudah_dikonfigurasi():
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/setMyCommands"
    try:
        res = session.post(url, json={"commands": TELEGRAM_COMMANDS}, timeout=10)
        if res.status_code == 200:
            print("[TELEGRAM] Menu perintah Telegram berhasil didaftarkan.")
        else:
            print(f"[TELEGRAM] Gagal daftar menu perintah ({res.status_code}): {res.text[:150]}")
    except requests.RequestException as e:
        print(f"[TELEGRAM] Error koneksi saat daftar menu perintah: {e}")


def ekstrak_perintah(text: str) -> str:
    """Mengambil nama perintah tanpa @username bot dan huruf kecil."""
    if not text:
        return ""
    cmd = text.strip().split()[0].lower()
    if "@" in cmd:
        cmd = cmd.split("@", 1)[0]
    return cmd


def buat_teks_bantuan() -> str:
    return (
        "PERINTAH KEAMANAN RUANGAN ESP32-CAM\n"
        "/foto - Ambil dan kirim foto terbaru (memakai flash)\n"
        "/status - Cek status sistem, PIR, YOLO, flash, jadwal\n"
        "/aktif - Aktifkan pemantauan otomatis\n"
        "/nonaktif - Nonaktifkan pemantauan otomatis (manual tetap jalan)\n"
        "/jadwal HH:MM-HH:MM - Atur jadwal aktif (atau /jadwal off)\n"
        "/riwayat - Lihat riwayat deteksi terakhir\n"
        "/rekap - Lihat rekap kejadian hari ini (otomatis jam 21:00)\n"
        "/flash_on - Nyalakan LED flash (manual)\n"
        "/flash_off - Matikan LED flash (manual)\n"
        "/flash_auto - Kembalikan flash ke mode otomatis (PIR + YOLO)\n"
        "/buzzer - Bunyikan buzzer ESP32 3 kali pendek\n"
        "/mode - Ganti mode PIR+YOLO / YOLO Only\n"
        "/bantuan - Tampilkan bantuan dan tombol keyboard"
    )


def buat_teks_status(settings_mgr: SystemSettingsManager | None = None) -> str:
    mgr = settings_mgr or settings_manager
    with state_lock:
        s = dict(sensor_state)
        r = dict(runtime_state)
        fusion = USE_PIR_FUSION
        manual_flash = manual_flash_override

    oto_aktif, oto_ket = mgr.apakah_otomatis_aktif()
    snap_cfg = mgr.get_snapshot()
    jadwal_str = snap_cfg["jadwal"] if snap_cfg["jadwal"] else "Tidak diatur (24 jam)"

    pir_str = "GERAK TERDETEKSI" if s["pir"] else "TIDAK ADA GERAKAN"
    orang_str = f"ADA ({r['person_count']})" if r["person_valid"] else "TIDAK ADA"
    flash_mode_esp = s.get("flash_mode", "on" if manual_flash else "auto")
    if flash_mode_esp == "on":
        mode_flash_label = "Manual ON"
    elif flash_mode_esp == "off":
        mode_flash_label = "Manual OFF"
    else:
        mode_flash_label = "Auto (PIR+YOLO)"
    flash_str = f"{'ON' if s['flash'] else 'OFF'} ({mode_flash_label})"
    uptime_s = s.get("uptime_ms", 0) / 1000.0
    age_str = f"{r['frame_age']:.2f}s" if r["frame_age"] is not None else "Belum ada frame"
    mode_str = "PIR + YOLO" if fusion else "YOLO Only"

    return (
        f"STATUS SISTEM KEAMANAN\n"
        f"ESP32: {'Online' if s['online'] else 'Offline'} (RSSI: {s['rssi']} dBm, Uptime: {uptime_s:.0f}s)\n"
        f"Pemantauan Otomatis: {'AKTIF' if oto_aktif else 'NONAKTIF'} ({oto_ket})\n"
        f"Jadwal: {jadwal_str}\n"
        f"Mode Deteksi: {mode_str}\n"
        f"PIR: {pir_str}\n"
        f"YOLO: ORANG: {orang_str}\n"
        f"Flash: {flash_str}\n"
        f"Video: {r['video_mode']}\n"
        f"FPS: {r['fps']:.1f} | Umur Frame: {age_str}\n"
        f"Parameter: conf={CONF_THRESH}, imgsz={IMG_SZ}"
    )


def buat_teks_riwayat(db: HistoryDatabase, limit: int = 5) -> str:
    rows = db.ambil_riwayat_terbaru(limit=limit)
    if not rows:
        return "RIWAYAT DETEKSI\nBelum ada kejadian yang tercatat di database."
    lines = [f"RIWAYAT DETEKSI ({len(rows)} terbaru):"]
    for row in rows:
        status = "ALARM PALSU" if row["false_alarm"] else "Valid"
        lines.append(
            f"#{row['id']} | {row['timestamp']} | {row['person_count']} orang "
            f"(conf maks {row['max_confidence']:.2f}) | {status}"
        )
    return "\n".join(lines)


def buat_teks_rekap(date_str: str, db: HistoryDatabase, otomatis: bool = False) -> str:
    rekap = db.ambil_rekap_harian(date_str)
    total = int(rekap.get("total", 0) or 0)
    header = "REKAP HARIAN OTOMATIS (21:00)" if otomatis else "REKAP KEJADIAN HARIAN"
    if total == 0:
        return f"{header}\nTanggal: {date_str}\nTotal deteksi: 0 kejadian."
    return (
        f"{header}\n"
        f"Tanggal: {date_str}\n"
        f"Total deteksi: {total} kejadian\n"
        f"Valid: {int(rekap['valid_count'])} | Alarm palsu: {int(rekap['false_alarm_count'])}\n"
        f"Orang terbanyak: {int(rekap['max_persons'])}\n"
        f"Confidence rata-rata: {float(rekap['avg_conf']):.2f} (maks {float(rekap['peak_conf']):.2f})\n"
        f"Pertama: {rekap['first_ts']}\n"
        f"Terakhir: {rekap['last_ts']}"
    )


def cek_rekap_harian_otomatis(
    now_dt: datetime,
    settings_mgr: SystemSettingsManager,
    db: HistoryDatabase,
    recap_hour: int = DAILY_RECAP_HOUR,
) -> str | None:
    """Mengembalikan teks rekap jika sudah pukul 21:00 dan belum dikirim hari ini."""
    if now_dt.hour != recap_hour:
        return None
    today_str = now_dt.strftime("%Y-%m-%d")
    if settings_mgr.get_last_recap_date() == today_str:
        return None
    settings_mgr.set_last_recap_date(today_str)
    return buat_teks_rekap(today_str, db, otomatis=True)


def ambil_frame_untuk_foto(
    cam: ESP32CameraReader,
    session: requests.Session | None = None,
) -> tuple[object | None, float, bool]:
    """Mengambil frame untuk /foto; selalu menyalakan flash sementara (~0.7s) jika belum menyala."""
    status_terbaru = ambil_status_esp32(session=session, timeout=1.5)
    if status_terbaru is not None:
        flash_aktif = bool(status_terbaru.get("flash", False))
        flash_on_ms = int(status_terbaru.get("flash_on_ms", 0))
    else:
        with state_lock:
            flash_aktif = bool(sensor_state["flash"])
            flash_on_ms = int(sensor_state["flash_on_ms"])

    pakai_flash_sebentar = not flash_aktif
    if pakai_flash_sebentar:
        log_sistem("FLASH", "NYALA sementara untuk /foto...")
        pulse_start = time.monotonic()
        ok_pulse, msg_pulse = atur_flash_mode("pulse", async_mode=False, pulse_ms=FOTO_FLASH_PULSE_MS)
        if not ok_pulse:
            log_sistem("TELEGRAM", f"Peringatan flash pulse gagal: {msg_pulse}")
        try:
            stop_event.wait(FLASH_WARMUP_S + 0.08)
            frm, frm_ts = cam.get_frame()
            if frm is not None and frm_ts >= pulse_start + FLASH_WARMUP_S:
                umur = max(0.0, time.monotonic() - frm_ts)
                return frm, umur, True

            if getattr(cam, "mode", "") != "MJPEG Port 81":
                ambil_snapshot_esp32(session=session, timeout=1.5)
            snap = ambil_snapshot_esp32(session=session, timeout=2.5)
            if snap is not None:
                return snap, 0.0, True

            if frm is not None:
                return frm, max(0.0, time.monotonic() - frm_ts), True
            return None, 0.0, True
        finally:
            atur_flash_mode("pulse_end", async_mode=False)
            log_sistem("FLASH", "MATI (pulse /foto selesai)")

    # Jika flash sudah menyala tapi < 0.7s, tunggu stabil sebelum ambil foto
    if flash_aktif and flash_on_ms < int(FLASH_WARMUP_S * 1000):
        sisa_wait = max(0.0, FLASH_WARMUP_S - (flash_on_ms / 1000.0)) + 0.08
        t_wait_start = time.monotonic()
        stop_event.wait(sisa_wait)
        frm, frm_ts = cam.get_frame()
        if frm is not None and frm_ts >= t_wait_start:
            return frm, max(0.0, time.monotonic() - frm_ts), False
        snap = ambil_snapshot_esp32(session=session, timeout=2.5)
        if snap is not None:
            return snap, 0.0, False

    frm, frm_ts = cam.get_frame()
    if frm is not None:
        return frm, max(0.0, time.monotonic() - frm_ts), False

    snap = ambil_snapshot_esp32(session=session, timeout=2.5)
    if snap is not None:
        return snap, 0.0, False
    return None, 0.0, False


def kumpulkan_status_firebase(settings_mgr: SystemSettingsManager | None = None) -> dict:
    """Mengumpulkan snapshot status sistem untuk disinkronkan ke Firestore."""
    mgr = settings_mgr or settings_manager
    with state_lock:
        s = dict(sensor_state)
        r = dict(runtime_state)
        fusion = USE_PIR_FUSION
        manual_flash = manual_flash_override

    oto_aktif, oto_ket = mgr.apakah_otomatis_aktif()
    snap_cfg = mgr.get_snapshot()
    flash_mode_esp = s.get("flash_mode", "on" if manual_flash else "auto")
    if flash_mode_esp not in ("auto", "on", "off"):
        flash_mode_esp = "auto"

    return {
        "python_online": True,
        "esp32_online": bool(s.get("online", False)),
        "rssi": int(s.get("rssi", 0) or 0),
        "uptime_ms": int(s.get("uptime_ms", 0) or 0),
        "video_mode": str(r.get("video_mode", "")),
        "pir": bool(s.get("pir", False)),
        "orang_terdeteksi": bool(r.get("person_valid", False)),
        "jumlah_orang": int(r.get("person_count", 0) or 0),
        "flash": bool(s.get("flash", False)),
        "flash_mode": flash_mode_esp,
        "mode_deteksi": "PIR+YOLO" if fusion else "YOLO Only",
        "sistem_aktif": bool(snap_cfg.get("sistem_aktif", True)),
        "otomatis_aktif": bool(oto_aktif),
        "jadwal": snap_cfg.get("jadwal"),
        "status_oto_ket": str(oto_ket),
    }


def eksekusi_aksi_perintah(
    cmd_name: str,
    arg: str,
    cam: ESP32CameraReader,
    session: requests.Session | None = None,
    settings_mgr: SystemSettingsManager | None = None,
    db: HistoryDatabase | None = None,
    fb_sync: FirebaseSyncManager | None = None,
) -> tuple[bool, str, dict]:
    """Menjalankan perintah kontrol bersama untuk Telegram maupun aplikasi Flutter."""
    global USE_PIR_FUSION
    mgr = settings_mgr or settings_manager
    hist_db = db or history_db

    cmd = (cmd_name or "").strip().lower()
    if not cmd.startswith("/"):
        cmd = f"/{cmd}"
    arg = (arg or "").strip()

    if cmd in ("/bantuan", "/start"):
        return True, buat_teks_bantuan(), {"pakai_keyboard": True}

    if cmd == "/status":
        ambil_status_esp32(session=session, timeout=1.5)
        return True, buat_teks_status(settings_mgr=mgr), {"pakai_keyboard": True}

    if cmd == "/riwayat":
        limit = 5
        if arg:
            try:
                limit = max(1, min(15, int(arg)))
            except ValueError:
                return False, "Format: /riwayat atau /riwayat 10 (angka 1-15).", {"pakai_keyboard": False}
        return True, buat_teks_riwayat(hist_db, limit=limit), {"pakai_keyboard": True}

    if cmd == "/rekap":
        tgl = datetime.now().strftime("%Y-%m-%d")
        if arg:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", arg):
                return False, "Format tanggal salah. Gunakan /rekap atau /rekap YYYY-MM-DD.", {"pakai_keyboard": False}
            tgl = arg
        return True, buat_teks_rekap(tgl, hist_db, otomatis=False), {"pakai_keyboard": True}

    if cmd == "/aktif":
        mgr.set_aktif(True)
        oto_aktif, ket = mgr.apakah_otomatis_aktif()
        log_sistem("SISTEM", f"Perintah /aktif -> {ket}")
        pesan = f"Sistem pemantauan diaktifkan ({ket})."
        if not oto_aktif:
            pesan += "\nCatatan: saat ini di luar jam jadwal. Kirim /jadwal off jika ingin aktif 24 jam."
        return True, pesan, {"pakai_keyboard": True}

    if cmd == "/nonaktif":
        mgr.set_aktif(False)
        log_sistem("SISTEM", "Perintah /nonaktif -> pemantauan otomatis dimatikan.")
        pesan = (
            "Sistem pemantauan DINONAKTIFKAN.\n"
            "Tidak ada buzzer, flash, atau notifikasi otomatis. Perintah manual (/foto, /flash_on, dll) tetap jalan."
        )
        return True, pesan, {"pakai_keyboard": True}

    if cmd == "/jadwal":
        if not arg:
            snap_cfg = mgr.get_snapshot()
            oto_aktif, ket = mgr.apakah_otomatis_aktif()
            j_txt = snap_cfg["jadwal"] if snap_cfg["jadwal"] else "Belum diatur (aktif 24 jam)"
            pesan = (
                f"Jadwal saat ini: {j_txt}\nStatus sekarang: {'AKTIF' if oto_aktif else 'NONAKTIF'} ({ket})\n"
                "Contoh: /jadwal 22:00-06:00 atau /jadwal off"
            )
            return True, pesan, {"pakai_keyboard": True}
        if arg.lower() in ("off", "hapus", "nonaktif", "reset"):
            mgr.set_jadwal(None)
            log_sistem("SISTEM", "Jadwal dihapus (/jadwal off).")
            return True, "Jadwal dihapus. Sistem mengikuti /aktif dan /nonaktif 24 jam.", {"pakai_keyboard": False}
        parsed = parse_jadwal_str(arg)
        if not parsed:
            return (
                False,
                "Format jadwal tidak valid. Gunakan HH:MM-HH:MM (contoh: /jadwal 22:00-06:00) atau /jadwal off.",
                {"pakai_keyboard": False},
            )
        mgr.set_jadwal(parsed)
        oto_aktif, ket = mgr.apakah_otomatis_aktif()
        log_sistem("SISTEM", f"Jadwal diatur ke {parsed} ({ket})")
        pesan = f"Jadwal disimpan: {parsed}\nStatus sekarang: {'AKTIF' if oto_aktif else 'NONAKTIF'} ({ket})"
        return True, pesan, {"pakai_keyboard": True}

    if cmd == "/foto":
        frm, umur, pakai_flash_sebentar = ambil_frame_untuk_foto(cam, session=session)
        if frm is None:
            return False, "Kamera belum terhubung, frame belum tersedia.", {"pakai_keyboard": False}
        jam_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S WIB")
        caption = f"Foto Manual (/foto)\nWaktu: {jam_str}\nUmur frame: {umur:.2f}s"
        if pakai_flash_sebentar:
            caption += "\nFlash: Aktif sementara"
        if umur > MAX_FRAME_AGE_S:
            caption += "\nPERINGATAN: Frame lebih dari 3 detik (stream mungkin lambat/putus)."
        return True, caption, {
            "frame": frm,
            "umur": umur,
            "pakai_flash_sebentar": pakai_flash_sebentar,
            "caption": caption,
        }

    if cmd == "/flash_on":
        ok, msg = atur_flash_mode("on", async_mode=False)
        return ok, (f"Flash ON (Manual): {msg}" if ok else f"Gagal: {msg}"), {"pakai_keyboard": False}

    if cmd == "/flash_off":
        ok, msg = atur_flash_mode("off", async_mode=False)
        return ok, (f"Flash OFF (Manual): {msg}" if ok else f"Gagal: {msg}"), {"pakai_keyboard": False}

    if cmd == "/flash_auto":
        ok, msg = atur_flash_mode("auto", async_mode=False)
        status_txt = "Mode flash dikembalikan ke OTOMATIS (PIR + YOLO)."
        if not ok:
            status_txt += f" Peringatan: {msg}"
        else:
            status_txt += f" ({msg})"
        return ok, status_txt, {"pakai_keyboard": False}

    if cmd == "/buzzer":
        ok, msg = bunyikan_buzzer(
            n=MANUAL_BUZZER_N,
            on_ms=MANUAL_BUZZER_ON_MS,
            off_ms=MANUAL_BUZZER_OFF_MS,
            async_mode=False,
        )
        return ok, msg, {"pakai_keyboard": False}

    if cmd in ("/mode", "/mode_toggle", "/mode_set"):
        with state_lock:
            if cmd == "/mode_set" and arg:
                target_norm = arg.lower().replace(" ", "")
                if target_norm in ("pir+yolo", "pir_yolo", "fusion", "true", "1"):
                    USE_PIR_FUSION = True
                elif target_norm in ("yoloonly", "yolo_only", "yolo", "false", "0"):
                    USE_PIR_FUSION = False
                else:
                    return False, f"Nilai mode tidak valid: {arg}", {"pakai_keyboard": False}
            else:
                USE_PIR_FUSION = not USE_PIR_FUSION
            mode_baru = "PIR + YOLO Fusion" if USE_PIR_FUSION else "YOLO Only"
        log_sistem("KONTROL", f"Mode diubah ke: {mode_baru}")
        return True, f"Mode deteksi diubah menjadi: {mode_baru}", {"pakai_keyboard": False}

    if cmd == "/false_alarm":
        try:
            event_id = int(arg)
        except ValueError:
            return False, "ID kejadian tidak valid.", {}
        ok, status_msg, ev = hist_db.tandai_alarm_palsu(event_id, eval_dir=FALSE_ALARM_DIR)
        if ok and ev and fb_sync is not None:
            fb_sync.enqueue_false_alarm_update(event_id, str(ev.get("false_alarm_at", "")))
        return ok, status_msg, {"event": ev}

    return False, f"Perintah tidak dikenal: {cmd_name}", {}


def tangani_perintah_telegram(
    text_or_cmd: str,
    cam: ESP32CameraReader,
    session: requests.Session,
    coordinator=None,
    settings_mgr: SystemSettingsManager | None = None,
    db: HistoryDatabase | None = None,
    fb_sync: FirebaseSyncManager | None = None,
) -> None:
    mgr = settings_mgr or settings_manager
    hist_db = db or history_db

    raw_text = (text_or_cmd or "").strip()
    parts = raw_text.split(maxsplit=1)
    cmd = ekstrak_perintah(parts[0]) if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("/bantuan", "/start"):
        kirim_pesan_telegram(buat_teks_bantuan(), session=session, pakai_keyboard=True)
    elif cmd == "/status":
        kirim_pesan_telegram(buat_teks_status(settings_mgr=mgr), session=session, pakai_keyboard=True)
    elif cmd == "/riwayat":
        limit = 5
        if arg:
            try:
                limit = max(1, min(15, int(arg)))
            except ValueError:
                kirim_pesan_telegram("Format: /riwayat atau /riwayat 10 (angka 1-15).", session=session)
                return
        kirim_pesan_telegram(buat_teks_riwayat(hist_db, limit=limit), session=session, pakai_keyboard=True)
    elif cmd == "/rekap":
        tgl = datetime.now().strftime("%Y-%m-%d")
        if arg:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", arg):
                kirim_pesan_telegram("Format tanggal salah. Gunakan /rekap atau /rekap YYYY-MM-DD.", session=session)
                return
            tgl = arg
        kirim_pesan_telegram(buat_teks_rekap(tgl, hist_db, otomatis=False), session=session, pakai_keyboard=True)
    elif cmd == "/foto":
        ok, pesan, extra = eksekusi_aksi_perintah(
            cmd, arg, cam, session=session, settings_mgr=mgr, db=hist_db, fb_sync=fb_sync
        )
        if not ok or extra.get("frame") is None:
            kirim_pesan_telegram(pesan, session=session)
            return
        ok_send = kirim_foto_telegram(extra["frame"], extra["caption"], async_mode=False)
        if not ok_send:
            kirim_pesan_telegram("Gagal mengirim foto ke Telegram (lihat log terminal).", session=session)
    elif cmd in ("/aktif", "/nonaktif", "/jadwal", "/flash_on", "/flash_off", "/flash_auto", "/buzzer", "/mode"):
        _, pesan, extra = eksekusi_aksi_perintah(
            cmd, arg, cam, session=session, settings_mgr=mgr, db=hist_db, fb_sync=fb_sync
        )
        if fb_sync is not None:
            fb_sync.publish_status(kumpulkan_status_firebase(mgr))
        kirim_pesan_telegram(pesan, session=session, pakai_keyboard=bool(extra.get("pakai_keyboard", False)))
    else:
        kirim_pesan_telegram("Perintah tidak dikenal. Ketik /bantuan untuk daftar perintah.", session=session)


def tangani_callback_telegram(
    cb: dict,
    session: requests.Session,
    db: HistoryDatabase | None = None,
    fb_sync: FirebaseSyncManager | None = None,
) -> None:
    """Menangani klik tombol inline (seperti 'Alarm palsu') dari Telegram pemilik."""
    hist_db = db or history_db
    cb_id = str(cb.get("id", ""))
    from_id = str(cb.get("from", {}).get("id", ""))
    msg = cb.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))

    if from_id != str(CHAT_ID) and chat_id != str(CHAT_ID):
        log_sistem("TELEGRAM", f"Mengabaikan callback bukan pemilik: from={from_id} chat={chat_id}")
        return

    data = str(cb.get("data", ""))
    if data.startswith("false_alarm:"):
        try:
            event_id = int(data.split(":", 1)[1])
        except ValueError:
            jawab_callback_telegram(session, cb_id, "ID kejadian tidak valid.")
            return
        ok, status_msg, ev = hist_db.tandai_alarm_palsu(event_id, eval_dir=FALSE_ALARM_DIR)
        jawab_callback_telegram(session, cb_id, status_msg)
        log_sistem("EVALUASI", f"Callback alarm palsu -> {status_msg} (file={ev.get('eval_photo_path') if ev else '-'})")
        if ok and ev and fb_sync is not None:
            fb_sync.enqueue_false_alarm_update(event_id, str(ev.get("false_alarm_at", "")))
        if ok and msg.get("message_id") is not None:
            tandai_pesan_foto_palsu(
                session,
                chat_id or str(CHAT_ID),
                int(msg["message_id"]),
                str(msg.get("caption", "")),
            )
    elif data == "noop":
        jawab_callback_telegram(session, cb_id, "Kejadian ini sudah ditandai sebagai alarm palsu.")


def loop_polling_telegram(
    cam: ESP32CameraReader,
    coordinator=None,
    settings_mgr: SystemSettingsManager | None = None,
    db: HistoryDatabase | None = None,
    fb_sync: FirebaseSyncManager | None = None,
) -> None:
    """Polling Telegram di thread terpisah; melayani CHAT_ID pemilik untuk pesan dan callback."""
    if not telegram_sudah_dikonfigurasi():
        log_sistem("TELEGRAM", "Polling perintah dinonaktifkan karena BOT_TOKEN/CHAT_ID belum lengkap.")
        return

    session = requests.Session()
    set_menu_perintah_telegram(session)

    startup_epoch = time.time()
    offset = 0
    base_url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates"

    # Buang semua pesan lama yang masuk sebelum program dijalankan
    while not stop_event.is_set():
        try:
            res = session.get(base_url, params={"offset": offset, "timeout": 0}, timeout=10)
            if res.status_code != 200:
                log_sistem("TELEGRAM", f"Gagal flush pesan lama ({res.status_code}): {res.text[:150]}")
                break
            data = res.json()
            updates = data.get("result", [])
            if not updates:
                break
            offset = updates[-1]["update_id"] + 1
            log_sistem("TELEGRAM", f"Mengabaikan {len(updates)} pesan lama saat startup.")
        except (requests.RequestException, ValueError) as e:
            log_sistem("TELEGRAM", f"Error saat flush pesan lama: {e}")
            break

    log_sistem("TELEGRAM", "Bot siap menerima perintah pemilik.")

    while not stop_event.is_set():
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
                log_sistem("TELEGRAM", f"Error polling getUpdates ({res.status_code}): {res.text[:150]}")
                stop_event.wait(3.0)
                continue

            data = res.json()
            if not data.get("ok"):
                log_sistem("TELEGRAM", f"Respons API tidak ok: {data}")
                stop_event.wait(3.0)
                continue

            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                cb = upd.get("callback_query")
                if cb:
                    tangani_callback_telegram(cb, session, db=db, fb_sync=fb_sync)
                    continue

                msg = upd.get("message")
                if not msg:
                    continue

                sender_chat_id = str(msg.get("chat", {}).get("id", ""))
                if sender_chat_id != str(CHAT_ID):
                    log_sistem("TELEGRAM", f"Mengabaikan pesan dari chat_id bukan pemilik: {sender_chat_id}")
                    continue

                if msg.get("date", 0) < startup_epoch - 2:
                    log_sistem("TELEGRAM", "Mengabaikan pesan lama (sebelum program berjalan).")
                    continue

                text = (msg.get("text") or "").strip()
                cmd = ekstrak_perintah(text)
                if cmd.startswith("/"):
                    log_sistem("TELEGRAM", f"Perintah diterima: {text}")
                    tangani_perintah_telegram(
                        text,
                        cam,
                        session,
                        coordinator=coordinator,
                        settings_mgr=settings_mgr,
                        db=db,
                        fb_sync=fb_sync,
                    )
        except (requests.RequestException, ValueError) as e:
            log_sistem("TELEGRAM", f"Error koneksi polling Telegram: {e}")
            stop_event.wait(3.0)


def loop_polling_sensor() -> None:
    """Membaca status PIR dan Flash dari ESP32 setiap 0.20 detik + log perubahan berjam."""
    session = requests.Session()
    last_err_msg = ""
    last_err_time = 0.0
    prev_pir: bool | None = None
    prev_flash: bool | None = None
    prev_flash_mode: str | None = None
    prev_flash_reason: str | None = None
    flash_on_started_ts: float | None = None

    while not stop_event.is_set():
        try:
            r = session.get(f"{get_esp32_base_url()}/status", timeout=1.5)
            if r.status_code == 200:
                data = r.json()
                now_mono = time.monotonic()
                pir_val = bool(data.get("pir", False))
                pir_raw_val = bool(data.get("pir_raw", False))
                flash_val = bool(data.get("flash", False))
                flash_mode_val = str(data.get("flash_mode", "auto"))
                flash_reason_val = str(data.get("flash_reason", "IDLE"))
                flash_on_ms_val = data.get("flash_on_ms", 0)

                with state_lock:
                    sensor_state["pir"] = pir_val
                    sensor_state["pir_raw"] = pir_raw_val
                    sensor_state["flash"] = flash_val
                    sensor_state["flash_mode"] = flash_mode_val
                    sensor_state["flash_reason"] = flash_reason_val
                    sensor_state["flash_on_ms"] = flash_on_ms_val
                    sensor_state["uptime_ms"] = data.get("uptime_ms", 0)
                    sensor_state["status_rx_ts"] = now_mono
                    sensor_state["rssi"] = data.get("rssi", 0)
                    sensor_state["online"] = True

                if prev_pir is None or pir_val != prev_pir:
                    log_sistem("PIR", f"{'GERAK TERDETEKSI' if pir_val else 'TIDAK ADA GERAKAN'} (raw={'HIGH' if pir_raw_val else 'LOW'})")
                    prev_pir = pir_val

                if prev_flash is None or flash_val != prev_flash or flash_mode_val != prev_flash_mode:
                    if flash_val:
                        if prev_flash is not True:
                            flash_on_started_ts = now_mono - (float(flash_on_ms_val) / 1000.0)
                        log_sistem("FLASH", f"NYALA (Mode: {flash_mode_val} | Alasan: {flash_reason_val})")
                    else:
                        dur_str = ""
                        if prev_flash is True and flash_on_started_ts is not None:
                            dur_str = f"Durasi: {max(0.0, now_mono - flash_on_started_ts):.1f}s | "
                        flash_on_started_ts = None
                        log_sistem("FLASH", f"MATI ({dur_str}Mode: {flash_mode_val} | Alasan: {flash_reason_val})")
                    prev_flash = flash_val
                    prev_flash_mode = flash_mode_val
                    prev_flash_reason = flash_reason_val
                elif flash_val and flash_reason_val != prev_flash_reason:
                    log_sistem("FLASH", f"Status nyala diperbarui (Mode: {flash_mode_val} | Alasan: {flash_reason_val})")
                    prev_flash_reason = flash_reason_val

                if last_err_msg:
                    log_sistem("SENSOR", "Koneksi ke ESP32 pulih.")
                    last_err_msg = ""
            else:
                err_msg = f"HTTP {r.status_code} dari /status"
                with state_lock:
                    sensor_state["online"] = False
                    sensor_state["pir"] = False
                    sensor_state["pir_raw"] = False
                    sensor_state["flash"] = False
                now = time.monotonic()
                if err_msg != last_err_msg or now - last_err_time >= 5.0:
                    log_sistem("SENSOR", f"Gagal baca status ESP32: {err_msg}")
                    last_err_msg = err_msg
                    last_err_time = now
        except (requests.RequestException, ValueError) as e:
            err_msg = str(e)
            with state_lock:
                sensor_state["online"] = False
                sensor_state["pir"] = False
                sensor_state["pir_raw"] = False
                sensor_state["flash"] = False
            now = time.monotonic()
            if err_msg != last_err_msg or now - last_err_time >= 5.0:
                log_sistem("SENSOR", f"Error koneksi ke ESP32 ({ESP32_IP}): {err_msg}")
                last_err_msg = err_msg
                last_err_time = now

        stop_event.wait(SENSOR_POLL_INTERVAL_S)


def simpan_frame_uji(frame_bgr, folder: str = TEST_FRAME_DIR, prefix: str = "uji") -> str:
    """Menyimpan frame mentah (tanpa HUD/kotak) ke folder frame_uji untuk evaluasi model."""
    os.makedirs(folder, exist_ok=True)
    ts_str = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    path = os.path.join(folder, f"{prefix}_{ts_str}.jpg")
    cv2.imwrite(path, frame_bgr)
    return path


def gambar_kotak_analisis(frame_bgr, boxes: list[BoxDisplayInfo]) -> None:
    """Menggambar kotak hasil analisis: abu-abu untuk CALON/gagal, kuning tunggu PIR, hijau sudah dilaporkan."""
    for b in boxes:
        x1, y1, x2, y2 = (int(v) for v in b.bbox)
        if b.status == "SUDAH DILAPORKAN":
            warna = (0, 220, 0)
            teks = f"Orang #{b.logical_id} SUDAH DILAPORKAN ({b.conf:.0%})"
        elif b.status == "VALID":
            warna = (0, 215, 255)
            teks = f"Orang #{b.logical_id} {b.reason} ({b.conf:.0%})"
        else:
            # Kotak CALON atau gagal validasi pose/gerak tampil abu-abu beserta alasannya (tanpa label 'Orang')
            warna = (160, 160, 160)
            teks = f"ID #{b.logical_id} {b.reason} ({b.conf:.0%})"

        cv2.rectangle(frame_bgr, (x1, y1), (x2, y2), warna, 2)
        cv2.putText(frame_bgr, teks, (x1, max(108, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, warna, 2)


def gambar_hud_monitor(
    frame_bgr,
    fusion_mode: bool,
    otomatis_aktif: bool,
    status_oto_ket: str,
    video_mode: str,
    fps_smooth: float,
    frame_age: float,
    frame_basi: bool,
    pir_aktif: bool,
    flash_on: bool,
    manual_flash: bool,
    valid_person_count: int,
    online: bool,
) -> None:
    """Menggambar panel HUD status di bagian atas frame tampilan."""
    cv2.rectangle(frame_bgr, (0, 0), (frame_bgr.shape[1], 88), (15, 23, 42), -1)
    mode_txt = "PIR+YOLO" if fusion_mode else "YOLO ONLY"
    oto_txt = "AKTIF" if otomatis_aktif else "NONAKTIF"
    pir_txt = "PIR: GERAK TERDETEKSI" if pir_aktif else "PIR: TIDAK ADA GERAKAN"
    yolo_txt = f"ORANG VALID: {valid_person_count}" if valid_person_count > 0 else "ORANG VALID: 0"
    flash_mode_txt = "M" if manual_flash else "A"
    pir_clr = (0, 255, 255) if pir_aktif else (0, 255, 0)
    yolo_clr = (0, 220, 0) if valid_person_count > 0 else (200, 255, 200)
    age_clr = (0, 80, 255) if frame_basi else (220, 220, 220)

    cv2.putText(frame_bgr, f"Mode: {mode_txt} ({oto_txt}) | {video_mode} | FPS: {fps_smooth:.1f} | Umur: {frame_age:.2f}s",
                (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.46, age_clr, 1)
    cv2.putText(frame_bgr, f"{pir_txt} | Flash: {'ON' if flash_on else 'OFF'}({flash_mode_txt}) | pose={POSE_KEYPOINT_CONF:.2f}",
                (10, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.46, pir_clr, 1)
    cv2.putText(frame_bgr, f"{yolo_txt} | ESP: {'OK' if online else 'OFF'} | {status_oto_ket}",
                (10, 74), cv2.FONT_HERSHEY_SIMPLEX, 0.46, yolo_clr, 1)

    if frame_basi:
        cv2.putText(frame_bgr, f"FRAME BASI ({frame_age:.1f}s > {MAX_FRAME_AGE_S:.0f}s) - ANALISIS DIJEDA",
                    (10, 114), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (0, 0, 255), 2)


def dispatch_alert_event(
    event: DetectionAlertEvent,
    event_seq: int,
    raw_frame,
    cam: ESP32CameraReader,
    db: HistoryDatabase,
    manual_flash: bool,
    flash_currently_on: bool,
    fb_sync: FirebaseSyncManager | None = None,
) -> None:
    """Menjalankan efek samping peringatan (buzzer, flash sebentar, simpan SQLite, kirim Telegram) terpisah dari analisis."""
    log_sistem("BUZZER", f"Orang baru VALID (ID={event.logical_ids}) -> bunyi 2x (0.7s/0.6s/0.7s = 2 detik)")
    bunyikan_buzzer(
        n=ALERT_BUZZER_N,
        on_ms=ALERT_BUZZER_ON_MS,
        off_ms=ALERT_BUZZER_OFF_MS,
        async_mode=True,
    )

    def _worker() -> None:
        photo_raw = raw_frame.copy()
        used_pulse = False
        if not manual_flash and not flash_currently_on:
            ok_p, _ = atur_flash_mode("pulse", async_mode=False, pulse_ms=FOTO_FLASH_PULSE_MS)
            if ok_p:
                used_pulse = True
                pulse_t0 = time.monotonic()
                stop_event.wait(FLASH_WARMUP_S + 0.06)
                fresh_frm, fresh_ts = cam.get_frame()
                if fresh_frm is not None and fresh_ts >= pulse_t0 + FLASH_WARMUP_S:
                    photo_raw = fresh_frm
                else:
                    snap = ambil_snapshot_esp32(timeout=2.0)
                    if snap is not None:
                        photo_raw = snap
                atur_flash_mode("pulse_end", async_mode=False)

        photo_boxed = photo_raw.copy()
        gambar_kotak_analisis(photo_boxed, event.annotated_boxes)

        os.makedirs(HISTORY_PHOTO_DIR, exist_ok=True)
        ts_file = event.timestamp_dt.strftime("%Y%m%d_%H%M%S_%f")[:-3]
        boxed_path = os.path.join(HISTORY_PHOTO_DIR, f"event_{ts_file}_boxed.jpg")
        raw_path = os.path.join(HISTORY_PHOTO_DIR, f"event_{ts_file}_raw.jpg")
        cv2.imwrite(boxed_path, photo_boxed)
        cv2.imwrite(raw_path, photo_raw)

        event_id = db.simpan_kejadian(
            ts_dt=event.timestamp_dt,
            person_count=event.person_count,
            max_conf=event.max_conf,
            avg_conf=event.avg_conf,
            photo_path=boxed_path,
            raw_photo_path=raw_path,
        )

        if fb_sync is not None:
            fb_sync.enqueue_event(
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
        log_sistem(
            "ALERT",
            f"#{event_seq} (DB ID #{event_id}) {event.person_count} orang baru VALID "
            f"(conf={event.max_conf:.2f}, pulse={used_pulse}) -> Kirim Telegram!",
        )
        kirim_foto_telegram(
            photo_boxed,
            caption,
            async_mode=False,
            inline_keyboard=inline_btn,
            on_sent=lambda mid, eid=event_id: db.update_telegram_message_id(eid, mid),
        )

    threading.Thread(target=_worker, daemon=True).start()


# ================= PROGRAM UTAMA =================
def parse_args():
    parser = argparse.ArgumentParser(description="Monitor Keamanan ESP32-CAM + YOLOv8-Pose + PIR + Telegram")
    parser.add_argument("--ip", type=str, default=None, help="Override IP ESP32-CAM dari .env")
    parser.add_argument("--conf", type=float, default=None, help="Override confidence threshold (0.0 - 1.0)")
    parser.add_argument("--imgsz", type=int, default=None, help="Override ukuran gambar inferensi YOLO (mis. 320, 480, 640)")
    parser.add_argument("--headless", action="store_true", help="Jalankan tanpa jendela OpenCV (cocok untuk server/Raspberry Pi/VPS)")
    return parser.parse_args()


def main() -> None:
    global ESP32_IP, CONF_THRESH, IMG_SZ, USE_PIR_FUSION, manual_flash_override, HEADLESS_MODE

    args = parse_args()
    if args.ip:
        ESP32_IP = args.ip.strip()
    if args.conf is not None:
        CONF_THRESH = args.conf
    if args.imgsz is not None:
        IMG_SZ = args.imgsz
    if args.headless:
        HEADLESS_MODE = True

    if not ESP32_IP and not ESP32_BASE_URL:
        raise ValueError("ESP32_IP / ESP32_BASE_URL kosong! Isi di file .env atau jalankan dengan --ip <IP_ESP32>.")

    log_sistem("YOLO", f"Memuat model pose {POSE_MODEL_PATH} (conf={CONF_THRESH}, imgsz={IMG_SZ}, kpt_conf>={POSE_KEYPOINT_CONF})...")
    model = YOLO(POSE_MODEL_PATH)

    analyzer = PosePersonAnalyzer()
    pir_flash_ctrl = PirFlashCooldownController(cooldown_s=FLASH_PIR_COOLDOWN_S)
    conn_monitor = ConnectionMonitor(loss_threshold_s=CONNECTION_LOSS_ALERT_S)
    cam = ESP32CameraReader(
        ESP32_IP,
        stream_url=get_esp32_stream_url(),
        capture_url=f"{get_esp32_base_url()}/capture",
    )

    def _tangani_perintah_aplikasi(cmd_name: str, arg_str: str) -> tuple[bool, str, dict]:
        ok_cmd, msg_cmd, extra_cmd = eksekusi_aksi_perintah(
            cmd_name,
            arg_str,
            cam=cam,
            session=None,
            settings_mgr=settings_manager,
            db=history_db,
            fb_sync=fb_sync,
        )
        fb_sync.publish_status(kumpulkan_status_firebase(settings_manager))
        return ok_cmd, msg_cmd, extra_cmd

    fb_sync = FirebaseSyncManager(
        cred_path=FIREBASE_CRED_PATH,
        enabled=FIREBASE_ENABLED,
        stop_event=stop_event,
        log_fn=log_sistem,
        command_handler=_tangani_perintah_aplikasi,
    )
    fb_sync.start()

    threading.Thread(target=loop_polling_sensor, daemon=True).start()
    threading.Thread(
        target=loop_polling_telegram,
        args=(cam, None, settings_manager, history_db, fb_sync),
        daemon=True,
    ).start()
    atur_flash_mode("auto", async_mode=True)

    log_sistem("SISTEM", "Menunggu frame pertama dari ESP32-CAM...")
    if HEADLESS_MODE:
        log_sistem("SISTEM", "Mode HEADLESS aktif (tanpa jendela GUI OpenCV). Tekan Ctrl+C untuk berhenti.")
    else:
        print("Tombol Kontrol: [p] Mode Fusion/YOLO | [f] Toggle Flash | [a] Flash Auto | [b] Tes Buzzer | [s] Foto Manual | [u] Simpan Frame Uji | [q] Keluar")

    total_event = 0
    fps_smooth = 0.0
    last_loop_ts = time.monotonic()
    last_yolo_log_key = None
    last_recap_check_ts = 0.0

    def _cek_koneksi_dan_rekap(now_m: float, esp_ok: bool, cam_ok: bool) -> None:
        nonlocal last_recap_check_ts
        conn_evt, conn_dur = conn_monitor.update(now_m, esp_ok, cam_ok)
        if conn_evt == "DISCONNECTED":
            msg_putus = (
                f"PERINGATAN KONEKSI: ESP32 atau kamera terputus lebih dari {CONNECTION_LOSS_ALERT_S:.0f} detik! "
                f"(ESP32: {'Online' if esp_ok else 'Offline'}, Kamera: {'OK' if cam_ok else 'Terputus'})"
            )
            log_sistem("KONEKSI", msg_putus)
            threading.Thread(target=kirim_pesan_telegram, args=(msg_putus,), daemon=True).start()
        elif conn_evt == "RECONNECTED":
            msg_pulih = f"KONEKSI PULIH: ESP32-CAM dan kamera kembali tersambung (terputus {conn_dur:.0f} detik)."
            log_sistem("KONEKSI", msg_pulih)
            threading.Thread(target=kirim_pesan_telegram, args=(msg_pulih,), daemon=True).start()

        if now_m - last_recap_check_ts >= 15.0:
            last_recap_check_ts = now_m
            teks_rekap = cek_rekap_harian_otomatis(datetime.now(), settings_manager, history_db)
            if teks_rekap:
                log_sistem("REKAP", "Mengirim rekap otomatis pukul 21:00 ke Telegram...")
                threading.Thread(target=kirim_pesan_telegram, args=(teks_rekap,), daemon=True).start()

    try:
        while not stop_event.is_set():
            now_mono = time.monotonic()
            dt = now_mono - last_loop_ts
            last_loop_ts = now_mono
            if dt > 0:
                inst_fps = 1.0 / dt
                fps_smooth = inst_fps if fps_smooth == 0.0 else (0.85 * fps_smooth + 0.15 * inst_fps)

            frame, frame_ts = cam.get_frame()
            if frame is None:
                with state_lock:
                    online_now = sensor_state["online"]
                    runtime_state["fps"] = fps_smooth
                    runtime_state["frame_age"] = None
                    runtime_state["person_valid"] = False
                    runtime_state["person_count"] = 0
                    runtime_state["video_mode"] = cam.mode

                _cek_koneksi_dan_rekap(now_mono, online_now, False)
                fb_sync.publish_status(kumpulkan_status_firebase(settings_manager))

                if HEADLESS_MODE:
                    stop_event.wait(0.1)
                else:
                    blank = np.zeros((360, 640, 3), dtype=np.uint8)
                    cv2.putText(blank, f"Menghubungkan ke ESP32-CAM ({ESP32_IP or ESP32_BASE_URL})...", (35, 160),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 220, 255), 2)
                    cv2.putText(blank, f"Status: {cam.mode}", (35, 200),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)
                    cv2.imshow("ESP32-CAM YOLO + PIR Monitor", blank)
                    if cv2.waitKey(100) & 0xFF == ord("q"):
                        break
                continue

            frame_age = now_mono - frame_ts
            frame_basi = frame_age > MAX_FRAME_AGE_S
            raw_frame = frame.copy()

            # Ambil status sensor terbaru
            with state_lock:
                pir_aktif = sensor_state["pir"]
                flash_on = sensor_state["flash"]
                flash_mode_esp = sensor_state["flash_mode"]
                online = sensor_state["online"]
                fusion_mode = USE_PIR_FUSION
                manual_flash = manual_flash_override or (flash_mode_esp in ("on", "off"))

            _cek_koneksi_dan_rekap(now_mono, online, not frame_basi)
            otomatis_aktif, status_oto_ket = settings_manager.apakah_otomatis_aktif()

            # Ruangan gelap: PIR yang baru aktif menyalakan flash sebentar (jeda minimal 10 detik)
            if pir_flash_ctrl.update(now_mono, pir_aktif, flash_on, manual_flash, otomatis_aktif):
                log_sistem("FLASH", "PIR baru aktif -> nyalakan flash sebentar agar YOLO melihat (jeda >= 10s)")
                atur_flash_mode("pulse", async_mode=True, pulse_ms=FLASH_PIR_DURATION_MS)

            analysis = AnalysisResult(boxes=[], valid_person_count=0, alert_event=None, pir_within_window=False)

            if frame_basi:
                if last_yolo_log_key != ("PAUSE", "frame_basi"):
                    log_sistem("YOLO", f"Analisis dijeda (frame basi {frame_age:.1f}s > {MAX_FRAME_AGE_S:.0f}s).")
                    last_yolo_log_key = ("PAUSE", "frame_basi")
            else:
                # Satu alur analisis & tracking berjalan terus di kedua mode (tanpa kunci global)
                results = model.track(
                    raw_frame,
                    persist=True,
                    conf=CONF_THRESH,
                    imgsz=IMG_SZ,
                    verbose=False,
                )
                candidates = analyzer.extract_candidates(results[0] if results else None)
                analysis = analyzer.process_candidates(
                    candidates=candidates,
                    now=now_mono,
                    pir_active=pir_aktif,
                    fusion_mode=fusion_mode,
                    allow_alerts=otomatis_aktif,
                )

                status_summary = tuple((b.logical_id, b.status, b.reason) for b in analysis.boxes)
                if last_yolo_log_key != status_summary:
                    if analysis.boxes:
                        ringkasan = "; ".join(f"ID#{b.logical_id} {b.reason} ({b.conf:.0%})" for b in analysis.boxes)
                        log_sistem("YOLO", ringkasan)
                    else:
                        log_sistem("YOLO", "Tidak ada kandidat kotak.")
                    last_yolo_log_key = status_summary

            with state_lock:
                runtime_state["fps"] = fps_smooth
                runtime_state["frame_age"] = frame_age
                runtime_state["person_valid"] = analysis.valid_person_count > 0
                runtime_state["person_count"] = analysis.valid_person_count
                runtime_state["video_mode"] = cam.mode

            fb_sync.publish_status(kumpulkan_status_firebase(settings_manager))

            if analysis.alert_event is not None:
                total_event += 1
                dispatch_alert_event(
                    event=analysis.alert_event,
                    event_seq=total_event,
                    raw_frame=raw_frame,
                    cam=cam,
                    db=history_db,
                    manual_flash=manual_flash,
                    flash_currently_on=flash_on,
                    fb_sync=fb_sync,
                )

            if HEADLESS_MODE:
                stop_event.wait(0.01)
                continue

            # Lapisan Tampilan
            gambar_kotak_analisis(frame, analysis.boxes)
            gambar_hud_monitor(
                frame_bgr=frame,
                fusion_mode=fusion_mode,
                otomatis_aktif=otomatis_aktif,
                status_oto_ket=status_oto_ket,
                video_mode=cam.mode,
                fps_smooth=fps_smooth,
                frame_age=frame_age,
                frame_basi=frame_basi,
                pir_aktif=pir_aktif,
                flash_on=flash_on,
                manual_flash=manual_flash,
                valid_person_count=analysis.valid_person_count,
                online=online,
            )

            cv2.imshow("ESP32-CAM YOLO + PIR Monitor", frame)

            # Kontrol Keyboard
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            elif key == ord("p"):
                with state_lock:
                    USE_PIR_FUSION = not USE_PIR_FUSION
                    mode_baru = "PIR + YOLO Fusion" if USE_PIR_FUSION else "YOLO Only"
                log_sistem("KONTROL", f"Mode diubah ke: {mode_baru}")
            elif key == ord("f"):
                target_mode = "off" if flash_on else "on"
                atur_flash_mode(target_mode, async_mode=True)
                log_sistem("KONTROL", f"Flash manual -> {target_mode.upper()}")
            elif key == ord("a"):
                atur_flash_mode("auto", async_mode=True)
                log_sistem("KONTROL", "Flash dikembalikan ke mode otomatis (PIR + YOLO).")
            elif key == ord("b"):
                bunyikan_buzzer(
                    n=MANUAL_BUZZER_N,
                    on_ms=MANUAL_BUZZER_ON_MS,
                    off_ms=MANUAL_BUZZER_OFF_MS,
                    async_mode=True,
                )
                log_sistem("KONTROL", "Tes buzzer 3 kali pendek dikirim.")
            elif key == ord("s"):
                jam_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S WIB")
                kirim_foto_telegram(frame.copy(), f"Foto Manual dari Monitor YOLO\nWaktu: {jam_str}")
            elif key == ord("u"):
                saved_path = simpan_frame_uji(raw_frame)
                log_sistem("UJI", f"Frame uji mentah disimpan ke {saved_path}")
    except KeyboardInterrupt:
        log_sistem("SISTEM", "Program dihentikan pengguna (Ctrl+C).")

    stop_event.set()
    fb_sync.shutdown()
    atur_flash_mode("auto", async_mode=False)
    if not HEADLESS_MODE:
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
