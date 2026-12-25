# Stage 1: Build futuristic React + Tailwind Telegram Mini App
FROM node:20-alpine AS frontend-builder
WORKDIR /app/miniapp
COPY miniapp/package.json ./
RUN npm install
COPY miniapp/ ./
RUN npm run build

# Stage 2: Python Backend (FastAPI + Aiogram Bot + Static Mini App)
FROM python:3.12-slim
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core fonts-liberation && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY --from=frontend-builder /app/miniapp/dist ./miniapp/dist

EXPOSE 8000

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
