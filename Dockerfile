# Zwei Ziele im selben Repository: slim und full (Standard).
FROM caddy:2 AS caddy
FROM ghcr.io/astral-sh/uv:0.14 AS uv

FROM golang:1.27.5-bookworm AS hugo
COPY deploy/install-hugo.sh /install-hugo.sh
RUN sh /install-hugo.sh /

FROM golang:1.27.5-bookworm AS renderer
WORKDIR /src
COPY renderer/ ./
RUN GOTOOLCHAIN=local go build -trimpath -buildvcs=false -o /statichub-render .

FROM python:3.15-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/opt/browsers \
    DJANGO_SETTINGS_MODULE=config.settings.prod

# Das Caddy-Binary prüft die erzeugte Konfiguration (`caddy validate`) und lädt den
# Caddy-Container über dessen Admin-Schnittstelle neu. Es läuft hier nicht als Server.
COPY --from=caddy /usr/bin/caddy /usr/local/bin/caddy

WORKDIR /app

COPY pyproject.toml uv.lock ./
# Feste UID für gemeinsam nutzbare Volumes beider Varianten.
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin statichub \
    && mkdir -p /ipc /hugo-build /node /queue /data/releases /data/reviews /caddy-config /var/lib/geoip /var/log/statichub /app/var/static \
    && chown -R statichub:statichub /ipc /hugo-build /node /queue /data /caddy-config /var/lib/geoip /var/log/statichub /app/var

FROM base AS slim
ENV STATICHUB_SLIM=true
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --no-install-package playwright \
    --no-install-package greenlet --no-install-package pyee --no-install-package pillow --no-install-package pypdf
COPY --from=renderer /statichub-render /opt/venv/bin/statichub-render
COPY . .
USER 10001
EXPOSE 8000
CMD ["/app/deploy/slim.sh"]

FROM base AS full
# libatomic1 braucht der Node-Treiber von Playwright, bevor er die übrigen Pakete nachinstalliert.
# hadolint ignore=DL3008
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && uv sync --frozen --no-dev --no-install-project \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

# Das Renderprofil ändert sich auch bei neuen Schriften oder Browserdateien.
RUN find /opt/browsers /usr/share/fonts -type f -exec sha256sum {} + > /opt/render-profile

COPY --from=hugo /hugo /usr/local/bin/hugo
RUN hugo version
COPY --from=renderer /statichub-render /opt/venv/bin/statichub-render
COPY . .

USER 10001
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--timeout", "120", "--graceful-timeout", "30"]
