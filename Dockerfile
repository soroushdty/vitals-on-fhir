# SPDX-License-Identifier: AGPL-3.0-or-later
#
# vitals-on-fhir container image, for Linux hosts. See docs/docker.md.
#
#   docker build -t vitals-on-fhir .
#   docker run --rm --network host vitals-on-fhir
#
# Run it with host networking: the service then binds the host's loopback
# (127.0.0.1:8000) exactly as it does outside a container, and VOF_HOST keeps
# its default. A real device also needs the host's D-Bus system socket
# (-v /run/dbus:/run/dbus:ro), through which bleak talks to BlueZ.

ARG PYTHON_VERSION=3.12

# Build: install the locked dependencies and the project into /app/.venv.
FROM ghcr.io/astral-sh/uv:0.12.1 AS uv
FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies first, in their own layer, so a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE NOTICE ./
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable

# Runtime: the environment only, no build tools, run as an unprivileged user.
FROM python:${PYTHON_VERSION}-slim
LABEL org.opencontainers.image.title="vitals-on-fhir" \
      org.opencontainers.image.description="Vital signs from Bluetooth LE devices as FHIR R4 resources. Research and education only; not for real patient data." \
      org.opencontainers.image.source="https://github.com/soroushdty/vitals-on-fhir" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"
# tini runs as PID 1: uvicorn ends a graceful shutdown by sending itself the
# signal again, which the kernel ignores for PID 1, so without an init process
# `docker stop` waits out its timeout and then kills the service.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
COPY LICENSE NOTICE /usr/share/doc/vitals-on-fhir/
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1
# The working directory is where the service looks for config.yaml and .env:
# mount either here (read-only) to use it. Neither is in the image.
WORKDIR /app
# nobody, not a user of our own: the host's D-Bus daemon refuses a UID that has
# no account on the host, and nobody (65534) has one on practically every
# Linux distribution. Without it a real device cannot reach BlueZ.
USER 65534:65534
ENTRYPOINT ["tini", "--", "vitals-on-fhir"]
