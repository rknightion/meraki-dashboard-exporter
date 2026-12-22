# syntax=docker/dockerfile:1.29
ARG PY_VERSION=3.15

# --------------------------------------------------------------------------- #
# Builder stage - uses official Alpine image to compile wheels with uv
# --------------------------------------------------------------------------- #
# Digest-pinned for supply-chain immutability (#562). Renovate's built-in `dockerfile`
# manager natively tracks `FROM image:${ARG}@sha256:digest` (expands the ARG default to
# resolve the tag, then keeps the digest in sync with that tag) — no custom regex manager
# needed. The uv `COPY --from` pin below rides on the same built-in manager (#661).
# Pinned digest resolves to python:3.15-alpine3.23 (3.15.2-alpine3.23 on Alpine
# 3.23.8, multi-arch index incl. linux/amd64 + linux/arm64). Alpine avoids shipping
# Debian's libsystemd0/libudev1 runtime packages; their source package is affected by
# CVE-2026-16742 and Debian 13 has no fixed version.
FROM python:${PY_VERSION}-alpine3.23@sha256:32f06114a111c2467804d06194c5584f16804a78cfaf427fb1fcbb0b3391d0f1 AS builder

# Install system deps with cache mounts for faster rebuilds
RUN --mount=type=cache,target=/var/cache/apk,sharing=locked \
    apk add --no-cache \
        build-base \
        ca-certificates \
        libffi-dev \
        git \
        pkgconf

WORKDIR /app

# Configure uv for container builds
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

# Install uv from its official image, digest-pinned for supply-chain immutability (#562, #661).
# The @sha256 digest is an immutable content address for the whole image, committed here rather
# than fetched at build time alongside the artefact it would be verifying — the same guarantee the
# python base pins above rely on. Renovate's built-in `dockerfile` manager natively tracks
# `COPY --from` refs and updates the tag and digest together in one commit, so uv bumps land
# unattended. (The previous curl+tarball+sha256sum approach could not: Renovate bumped the version
# ARG but had no way to compute the tarball hashes, so every bump broke the build.)
# The image is a multi-arch index (linux/amd64 + linux/arm64), so no TARGETARCH handling is needed.
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/

# Copy dependency files first (most cacheable layer)
COPY pyproject.toml uv.lock ./

# Create virtual environment and install dependencies with cache mount
RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    uv sync --frozen --no-install-project --no-dev

# Copy application source code directly (not as a package)
COPY src/meraki_dashboard_exporter ./meraki_dashboard_exporter
RUN python -m compileall -q meraki_dashboard_exporter

# --------------------------------------------------------------------------- #
# Runtime stage - minimal Alpine-based Python image
# --------------------------------------------------------------------------- #
# Same digest pin as the builder stage above (#562) — both stages must resolve to the
# identical base image.
FROM python:${PY_VERSION}-alpine3.23@sha256:32f06114a111c2467804d06194c5584f16804a78cfaf427fb1fcbb0b3391d0f1 AS runtime

# Install runtime dependencies and create non-root user.
#
# `apk upgrade` runs FIRST and is deliberate, despite the digest pin above. Alpine
# publishes package fixes into the 3.23 repository continuously, but the upstream
# `python:3.15-alpine3.23` image is only rebuilt periodically, so between those
# rebuilds the pinned base carries packages with published fixes already available.
# Trivy gates publication on HIGH/CRITICAL, so that window does not merely warn --
# it blocks every image and chart the release pipeline would push, including a
# tagged stable release whose GitHub tag has already been cut. That is what
# happened to v2.1.0: libuuid 2.41.4-r0 in the pinned base picked up six HIGH CVEs
# (CVE-2026-53612/53613/53614/76642/78408/78410, all fixed in 2.41.6-r1) and every
# build from 2026-09-05 onward failed the gate, so no image was ever published for
# the tag. Upgrading here makes the gate self-healing at the cost of exact
# package-level reproducibility against the pinned digest. That trade is intentional:
# do not remove this to "restore" reproducibility.
# BuildKit can reuse this layer even with APK's --no-cache. Require the fixed
# Alpine 3.23 versions so this change rebuilds the layer and a stale mirror
# cannot leave the affected packages below the fixes.
# sqlite-libs is listed because Python's sqlite3 module loads it.
# GIT_COMMIT is declared above this RUN on purpose: BuildKit treats a declared ARG
# as part of every later RUN's cache key, so each new commit reruns `apk upgrade`
# instead of replaying a cached layer that predates a published fix.
# The application uses its uv-built venv. Remove unused base pip so its separately
# vendored trust store and HTTP libraries cannot remain vulnerable in the runtime.
#
# It also feeds meraki_exporter_build_info (MET-10, DEP-06). CI passes `github.sha`;
# local builds without the build-arg get `unknown`.
ARG GIT_COMMIT=unknown

RUN apk upgrade --no-cache \
    && apk add --no-cache ca-certificates \
        'busybox>=1.37.0-r34' \
        'busybox-binsh>=1.37.0-r34' \
        'ssl_client>=1.37.0-r34' \
        'sqlite-libs>=3.54.1-r1' \
        'libcrypto3>=3.5.10-r0' \
        'libssl3>=3.5.10-r0' \
    && python -m pip uninstall --yes pip \
    && adduser -D -u 1000 -s /sbin/nologin exporter

# Labels for container metadata (consolidated for single layer)
LABEL org.opencontainers.image.source="https://github.com/rknightion/meraki-dashboard-exporter" \
      org.opencontainers.image.description="Prometheus exporter for Cisco Meraki Dashboard API metrics" \
      org.opencontainers.image.vendor="Rob Knight" \
      org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /app

# Copy the virtual environment from builder (uv compiled installed packages)
COPY --link --from=builder --chown=1000:1000 /app/.venv /app/.venv

# Copy application code from builder
COPY --link --from=builder --chown=1000:1000 /app/meraki_dashboard_exporter ./meraki_dashboard_exporter

# Copy entrypoint script
COPY --link --chown=1000:1000 docker-entrypoint.py ./

# Bake the build-time version into the image (F-118). The repo pyproject.toml is
# not present in the runtime stage and deps are installed with
# `uv sync --no-install-project`, so both of get_version()'s local sources miss;
# MERAKI_EXPORTER_VERSION is the runtime fallback surfaced in /status, the web UI,
# and the OTel service.version resource attribute. Passed via
# `--build-arg APP_VERSION=<version>` (see CI wiring); defaults to the dev sentinel.
ARG APP_VERSION=0.0.0+dev

# Environment setup - use the venv Python
# uv compiles installed packages and compileall compiles the application package
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    MERAKI_EXPORTER_VERSION=${APP_VERSION} \
    MERAKI_EXPORTER_COMMIT=${GIT_COMMIT}

# Switch to non-root user. Stays the NAME, not the uid: `just image-verify`
# asserts Config.User is exactly `exporter` as a deploy guard (F-119), and the
# chart sets runAsUser/fsGroup 1000 explicitly, so runAsNonRoot already has a
# numeric uid to compare and hadolint's DL3066 does not apply here.
USER exporter

# Expose metrics port
EXPOSE 9099

# Health check. Reads the configurable server port from the same env var the
# app itself uses (MERAKI_EXPORTER_SERVER__PORT, default 9099) so overriding
# the port at `docker run` time doesn't leave the baked-in check probing the
# wrong port.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import os, httpx; port = os.environ.get('MERAKI_EXPORTER_SERVER__PORT', '9099'); httpx.get(f'http://localhost:{port}/health').raise_for_status()"]

# Use ENTRYPOINT for the main command
ENTRYPOINT ["python", "docker-entrypoint.py"]
