# Dockerfile khusus Hugging Face Spaces (Docker SDK, Free CPU Basic 2 vCPU / 16 GB RAM)
# Jalankan sebagai user non-root (UID 1000) dan listen di port 7860 sesuai standar HF Spaces.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CLOUD_HOST=0.0.0.0 \
    CLOUD_PORT=7860 \
    DATA_DIR=/app/data \
    FIREBASE_ENABLED=true \
    TZ=Asia/Jakarta \
    HOME=/home/user \
    YOLO_CONFIG_DIR=/tmp/Ultralytics \
    MPLCONFIGDIR=/tmp/matplotlib

RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgomp1 \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

COPY --chown=user:user monitor_yolo_pir.py firebase_sync.py cloud_server.py yolov8n-pose.pt ./
RUN mkdir -p /app/data && chown -R user:user /app

USER user

EXPOSE 7860

CMD ["python", "cloud_server.py"]
