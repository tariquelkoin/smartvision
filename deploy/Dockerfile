FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt backend/requirements-docker.txt ./
RUN pip install -r requirements-docker.txt

COPY backend/ ./
RUN useradd --create-home --uid 1000 sv && mkdir -p /data && chown sv /data
USER sv

ENV SV_STORAGE_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "app.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
