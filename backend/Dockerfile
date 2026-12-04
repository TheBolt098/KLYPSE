FROM python:3.12-slim-bookworm AS studio
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 KLYPSE_DATA_DIR=/data
WORKDIR /app
COPY backend/requirements.txt backend/
COPY backend/*.py backend/
COPY public/media/sample.mp4 public/media/sample.mp4
RUN --mount=type=secret,id=pip_ca set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core ca-certificates; \
    rm -rf /var/lib/apt/lists/*; \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install --disable-pip-version-check --no-cache-dir -r backend/requirements.txt; \
    groupadd --gid 10001 studio; \
    useradd --uid 10001 --gid studio --no-create-home studio; \
    install -d -m 0700 -o studio -g studio /data
USER studio
EXPOSE 8000
CMD ["uvicorn","backend.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]

FROM studio AS whisper
USER root
RUN --mount=type=secret,id=pip_ca set -eu; \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install --disable-pip-version-check --no-cache-dir faster-whisper==1.2.1
USER studio

FROM studio AS runtime
