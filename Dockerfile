FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    FORCE_HTTPS_HEADERS=true \
    TRUST_PROXY_HEADERS=true

WORKDIR /app

# Install runtime libs required for Pillow / libheif / webp / avif
RUN apt-get update && apt-get install -y --no-install-recommends \
    libheif1 \
    libjpeg62-turbo \
    libpng16-16 \
    libwebp7 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY converter.py web.py ads.txt ./
COPY app ./app

# Run as non-root user for security
RUN useradd --create-home appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn web:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
