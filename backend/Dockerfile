# syntax=docker/dockerfile:1
# ------------------------------------------------------------
# LMS backend image: Django ASGI (HTTP + WebSocket chat) served by Uvicorn
# with several worker processes.
# Settings are NOT baked in: ECS injects them from AWS Secrets Manager.
# ------------------------------------------------------------
FROM node:22.23.4-bookworm-slim AS youtube-node
FROM python:3.12-slim

# PIP_DEFAULT_TIMEOUT / PIP_RETRIES: tolerate slow or flaky connections to PyPI
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10

WORKDIR /app

# YouTube's EJS challenge solver needs Node >=22 in the backend container.
# Copy only the runtime, not npm or another application's configuration.
COPY --from=youtube-node /usr/local/bin/node /usr/local/bin/node
RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && node -e "if (Number(process.versions.node.split('.')[0]) < 22) process.exit(1)"

# Dependencies first so this layer is cached when only code changes.
# The cache mount keeps pip's downloads on the build machine between builds
# (not in the image), so a failed or changed install doesn't re-download everything.
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt

# Studio's exact tokenizer must also work in workers without network access.
# Use an image-owned cache shared by root at build time and appuser at runtime.
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

# RapidOCR downloads its models into site-packages on first use, which the
# unprivileged app user below cannot write to. Fetch the models used for
# scanned assignment answers now (same settings as
# learner_api.assignment_answer_text.ocr_engine_for_answers).
COPY verify_local_ocr.py /tmp/verify_local_ocr.py
RUN python /tmp/verify_local_ocr.py

# Uvicorn for the container only (the VPS keeps Daphne from requirements.txt).
# Unlike Daphne it runs several worker processes on one port; [standard] adds
# WebSocket support for Module Collaboration.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install "uvicorn[standard]==0.34.0"

COPY . .

# Ephemeral tutor-video tasks use these local models; API/coach code does not
# load them. Hash verification prevents mutable upstream model replacements.
RUN python download_tutor_video_models.py
ENV TUTOR_VIDEO_MODEL_DIR=/opt/tutor-video/models

# Run as an unprivileged user
# and give it the folders the app writes to on local disk: media/ (quiz
# packages, SCORM extraction, other uploads) and private_media/ (signature
# images when Azure isn't configured). Without this, uploads failed with
# "PermissionError: Permission denied: '/app/media'".
# Fargate disk is per task and temporary: files that must be kept and shared
# between tasks belong in Azure/S3.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/media /app/private_media \
    && chown -R appuser:appuser /app/media /app/private_media
USER appuser

# This must succeed with the real runtime permissions and no model downloads.
# RapidOCR loads lazily: constructing the engine during build is insufficient.
RUN python /tmp/verify_local_ocr.py --offline
RUN --network=none python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

# Each API runs as its own ECS service on its own port, as on the VPS
# (8001 curriculum_api ... 8009 login_api; see infrastructure/variables.tf).
# The service sets PORT; 8000 is only the local default.
# WEB_CONCURRENCY = worker processes per container (ECS sets it).
ENV PORT=8000 \
    WEB_CONCURRENCY=1
EXPOSE 8000-8009

# Uvicorn serves HTTP and WebSockets on one port with WEB_CONCURRENCY processes,
# so one container can use more than one CPU thread for ordinary Django views.
# config/serve.py starts it with the same options as
#   uvicorn config.asgi:application --host 0.0.0.0 --port $PORT
#     --workers $WEB_CONCURRENCY --proxy-headers --forwarded-allow-ips '*' --lifespan off
#   --proxy-headers/--forwarded-allow-ips: client IP from the load balancer's
#     X-Forwarded-For (tasks are only reachable through the load balancer)
#   --lifespan off: the Channels router has no lifespan handler
# and, with 2+ workers, restarts a worker whose memory has grown too large
# (after its open requests finish), so a task never reaches its memory limit.
# /health/ is answered in config/health.py for the load balancer.
# The entrypoint `exec`s it as PID 1, so it receives ECS's stop signal and shuts down cleanly.
# docker-entrypoint.sh writes secret files (e.g. the YouTube cookies) first
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "-m", "config.serve"]
