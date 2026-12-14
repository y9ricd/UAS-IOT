# Image ringan Python untuk menjalankan monitor_yolo_pir.py --headless di Cloud VPS
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HEADLESS=true \
    DATA_DIR=/app/data \
    TZ=Asia/Jakarta

# Dependency minimal sistem untuk OpenCV headless & zona waktu WIB
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgomp1 \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

COPY monitor_yolo_pir.py firebase_sync.py cloud_server.py yolov8n-pose.pt ./

RUN mkdir -p /app/data

# Kredensial (.env dan serviceAccountKey.json) di-mount saat runtime lewat docker-compose.yml
CMD ["python", "monitor_yolo_pir.py", "--headless"]
