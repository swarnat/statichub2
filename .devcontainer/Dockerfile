FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm

# hadolint ignore=DL3008
# Das mitgelieferte Yarn-Repository hat einen abgelaufenen Schlüssel und wird nicht gebraucht.
RUN rm -f /etc/apt/sources.list.d/yarn.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client shellcheck \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/
