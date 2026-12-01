FROM mirror.gcr.io/library/python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/gateway:/app/scripts:/app/web
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY gateway/requirements.lock ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.lock
COPY --chmod=0644 gateway/server.py gateway/hub_data.py gateway/cloud_auth.py gateway/codex_mcp.py gateway/hub_catalog.py /app/gateway/
COPY --chmod=0644 scripts/hub.py /app/scripts/
COPY --chmod=0644 web/console.py web/catalog_view.py /app/web/
COPY --chmod=0644 web/assets/hub.css web/assets/hub.js /app/web/assets/
RUN mkdir /app/runtime
USER 65532:65532
CMD ["python", "/app/web/console.py"]
