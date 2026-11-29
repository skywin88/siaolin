FROM python:3.10-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    postgresql-client \
    ffmpeg \
    sqlite3 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

# Create writable runtime directories owned by appuser:appgroup so named Docker
# volumes mounted on /app/logs and /app/celerybeat inherit safe non-root ownership [I-C5].
RUN addgroup --system appgroup && \
    adduser --system --ingroup appgroup appuser && \
    mkdir -p /app/logs /app/celerybeat /app/staticfiles /app/static/hls /app/static/images /app/media && \
    chown -R appuser:appgroup /app && \
    chmod 775 /app/logs /app/celerybeat

USER appuser

EXPOSE 8000

STOPSIGNAL SIGTERM

CMD ["gunicorn", "server.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "4", "--worker-tmp-dir", "/dev/shm", "--max-requests", "1000", "--max-requests-jitter", "100", "--timeout", "60", "--graceful-timeout", "30", "--keep-alive", "5"]
