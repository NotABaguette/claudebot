# X3 LibreOffice recalculation worker (desk.xlsx.recalc.LibreOfficeRecalculator / LibreOfficeTracer).
#
# Build:  docker build -f office/desk/docker/recalc-lo.Dockerfile -t desk-recalc-lo office/desk
# Run with no network, a read-only root, scratch on tmpfs and a memory cap, e.g.
#   docker run --rm --network none --read-only --tmpfs /tmp:rw,size=2g --memory 2g --pids-limit 256 \
#     --cap-drop ALL --security-opt no-new-privileges desk-recalc-lo ...
# Each recalculation still uses its own temporary directory and throwaway LibreOffice profile, a hard
# deadline and a killed process tree (see desk/xlsx/recalc.py); the container is the outer fence.
#
# LibreOffice is pinned (PLAN: 24.8 or later). Debian trixie ships 25.2; bump LO_VERSION deliberately
# and re-run the X3 acceptance tests (tests/test_x3_libreoffice.py) on every change.

FROM debian:trixie-slim

ARG LO_VERSION=4:25.2.3-2
ARG UV_VERSION=0.7.2

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    SAL_USE_VCLPLUGIN=svp \
    SOFFICE=/usr/bin/soffice \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_LINK_MODE=copy

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      "libreoffice-calc-nogui=${LO_VERSION}" \
      "libreoffice-core-nogui=${LO_VERSION}" \
      fonts-dejavu-core fonts-noto-core fonts-vazirmatn \
      ca-certificates curl \
 && apt-get purge -y --auto-remove libreoffice-java-common default-jre-headless || true \
 && rm -rf /var/lib/apt/lists/*

# Python 3.12 for the desk package (uv-managed, pinned by uv.lock)
RUN curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" | env UV_INSTALL_DIR=/usr/local/bin sh

RUN useradd --create-home --uid 10001 recalc
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY desk ./desk
RUN uv sync --frozen --no-dev --extra xlsx && chown -R recalc /app

USER recalc
# Fails the build if LibreOffice cannot start headless in this image.
RUN soffice -env:UserInstallation=file:///tmp/lo-probe --headless --version && rm -rf /tmp/lo-probe

ENTRYPOINT ["/app/.venv/bin/python"]
