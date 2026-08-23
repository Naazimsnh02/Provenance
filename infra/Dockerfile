# Provenance on Cloud Run. PRD §10.
#
# Two stages so the runtime image carries no build toolchain. The wheel is built
# once and installed into a clean layer; pip, hatchling and the source tree do
# not ship to production.
#
# Build from the repository root, not from `infra/`:
#     docker build -f infra/Dockerfile -t provenance .

# ---- build ------------------------------------------------------------------
FROM python:3.13-slim AS build

WORKDIR /src

# Dependency resolution is the slow layer and it changes far less often than the
# source, so the manifest is copied on its own first and the layer cache holds
# across ordinary code edits.
COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m pip install --no-cache-dir --upgrade pip build \
    && python -m build --wheel --outdir /dist

# ---- runtime ----------------------------------------------------------------
FROM python:3.13-slim AS runtime

# Unbuffered so Cloud Logging sees a log line when it is written rather than
# when the buffer happens to flush -- which matters when the thing you are
# debugging is why the process stopped writing.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080

WORKDIR /app

COPY --from=build /dist/*.whl /tmp/
RUN python -m pip install --no-cache-dir /tmp/*.whl && rm -rf /tmp/*.whl

# Runtime data that is not part of the wheel. `config/` is governance
# configuration -- the tier table is read at startup, so the image is useless
# without it. `web/` is the demo UI, mounted at the Cloud Run root URL.
# `PROVENANCE_ROOT` above is what points `config.REPO_ROOT` here; installed as a
# wheel the module-relative path would land inside site-packages instead.
COPY config ./config
COPY web ./web

# Non-root. Cloud Run does not require it; a container that runs as root when it
# has no reason to is just an unforced error.
RUN useradd --create-home --uid 1000 provenance \
    && chown -R provenance:provenance /app
USER provenance

EXPOSE 8080

# One worker. The broker holds per-agent executor registries and the grace-window
# sweeper is triggered by Cloud Scheduler against a single instance; Cloud Run
# scales by adding instances, so adding in-process workers would only duplicate
# state without adding throughput.
CMD exec uvicorn provenance.api.main:app --host 0.0.0.0 --port ${PORT} --workers 1
