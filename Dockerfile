FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 TZ=Asia/Kolkata DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core fonts-noto-color-emoji \
      fontconfig tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN pip install --no-cache-dir -e . && chmod +x scripts/healthcheck.sh && useradd -m cf && chown -R cf /app
USER cf
HEALTHCHECK --interval=5m --timeout=10s CMD scripts/healthcheck.sh
CMD ["clipfactory", "daemon"]
