# 1) Build the React frontend (baked with same-origin API: /api)
FROM node:20-alpine AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_URL=/api
RUN npm run build

# 2) Python runtime: FastAPI serves /api + the built frontend (static/)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    EMBED_CACHE_DIR=/app/.models \
    PORT=8000
WORKDIR /app/backend
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY --from=frontend-build /app/frontend/dist ./static
RUN mkdir -p /data /app/.models

# Pre-download the local embedding model during build so first boot is instant
# (no ~130MB HuggingFace download on first user request).
RUN python -c "
from fastembed import TextEmbedding
TextEmbedding(model_name='BAAI/bge-small-en-v1.5', cache_dir='/app/.models')
list(TextEmbedding(model_name='BAAI/bge-small-en-v1.5', cache_dir='/app/.models').embed(['warmup']))
" 2>&1 | tail -3 || true

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=3).getcode()==200 else 1)"

# Copy baked-in model into DATA_DIR/models on first boot if the volume is empty
CMD sh -c "mkdir -p /data/models && cp -n /app/.models/* /data/models/ 2>/dev/null; uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"