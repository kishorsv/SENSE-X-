# syntax=docker/dockerfile:1
# SENSE-X — single container serving API + WebSocket + built React dashboard.
# Render builds this image in the cloud (no local Docker required).

# ---- Stage 1: build the React/Vite frontend ----
FROM node:22-slim AS web
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: Python runtime serving API + static frontend ----
FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Mirror the repository layout: ROOT (computed in code from backend/app/…)
# must contain backend/, frontend/dist and data/.
COPY backend/ backend/
COPY data/ data/
COPY --from=web /build/dist frontend/dist

WORKDIR /app/backend
# Render assigns $PORT; fall back to 10000 for plain `docker run`.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --log-level warning"]
