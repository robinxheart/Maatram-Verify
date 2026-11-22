# Maatram Verify API — deterministic OCR pipeline
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Tesseract + OpenCV system libraries, plus DejaVu fonts used to render the
# deterministic synthetic documents when SEED_ON_START is enabled.
# tesseract-ocr-eng is explicit because --no-install-recommends would otherwise
# skip the language pack.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        libgl1 \
        libglib2.0-0 \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Debian keeps the language data in /usr/share/tesseract-ocr/<major>/tessdata,
# not next to the /usr/bin/tesseract binary. Confirm the real location during
# the build so a base-image change fails here instead of at runtime.
ENV TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata

RUN find / -name "eng.traineddata" 2>/dev/null | tee /tmp/eng-paths.txt \
    && grep -qx "$TESSDATA_PREFIX/eng.traineddata" /tmp/eng-paths.txt

RUN tesseract --list-langs | grep -q eng

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY assets ./assets
COPY scripts ./scripts
COPY .env.example ./.env.example

# Local fallbacks; Render mounts a persistent disk over /var/data in production.
RUN mkdir -p /app/data /app/reports /app/synthetic

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
