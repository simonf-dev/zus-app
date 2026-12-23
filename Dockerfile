# --- frontend -----------------------------------------------------------------
FROM node:20-bookworm-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- backend ------------------------------------------------------------------
FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    NUMBA_CACHE_DIR=/tmp/numba-cache \
    ZUS_DATA_DIR=/data ZUS_STATIC_DIR=/app/frontend/dist
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
RUN pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/ ./
COPY --from=frontend /app/frontend/dist /app/frontend/dist
# score-view.js potřebuje i HTML report z CLI
COPY frontend/src/score-view.js /app/frontend/src/score-view.js
# předkompilovat numba DP a stáhnout váhy CREPE do image (první analýza pak není pomalá)
RUN python -c "import numpy as np, torchcrepe; from zus.align import align; \
    align(np.full(300, 69.0), np.ones(300), np.array([69.0, 71.0]), np.zeros(300), np.array([0.5, 0.5]), 0.01); \
    torchcrepe.load.model('cpu', 'tiny')"
RUN useradd -m -u 1000 zus && mkdir -p /data && chown -R zus /data /tmp
USER zus
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["uvicorn", "zus.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
