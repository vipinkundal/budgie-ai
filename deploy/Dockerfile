FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 /inbox

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

USER 10001:10001
CMD ["budgie-ai", "serve-uploads", "--bind", "0.0.0.0", "--inbox", "/inbox", "--pending", "/quarantine", "--apk", "/downloads/budgie-ai.apk", "--trust-proxy"]
