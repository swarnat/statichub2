FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm

# Das mitgelieferte Yarn-Repository hat einen abgelaufenen Schlüssel und wird nicht gebraucht.
# hadolint ignore=DL3008
RUN rm -f /etc/apt/sources.list.d/yarn.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client shellcheck \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

COPY --from=golang:1.26.12-bookworm /usr/local/go /usr/local/go
ENV PATH="/usr/local/go/bin:${PATH}"
