# syntax=docker/dockerfile:1.7
# forge-office-desk (PLAN.md R4.2, U1): one image for desk-api, desk-worker and desk-recalc.
# Python 3.12 with the `desk` package and its locked dependencies, LibreOffice (pinned to a release series, as in
# office/desk/docker/recalc-lo.Dockerfile), and the Persian/Arabic fonts the department's workbooks use. Nothing is
# resolved or downloaded at run time: no pip, no uv, no font fetches.
#
# Build (Build-Bundle.ps1 does this; BuildKit is required for the named context):
#   docker build -f office/deploy/images/desk.Dockerfile \
#     --build-context support=office/deploy/images/support -t forge-office-desk:<version> office/desk
#
# Runs as the non-root user `desk` (uid 10010). compose.yaml adds a read-only root, a tmpfs /tmp, no capabilities.

ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.7.2
ARG BASE_IMAGE=debian:trixie-slim

FROM ${UV_IMAGE} AS uv

FROM ${BASE_IMAGE}
# LibreOffice series: X3's acceptance tests ran on 25.2 (Debian trixie). The glob keeps the series and takes
# Debian's point and security releases; the exact version installed is recorded in /opt/forge-office/versions.
ARG LO_VERSION=4:25.2.*
ARG PYTHON_VERSION=3.12
# The extras the pilot runs (pyproject.toml); `evidence` (S3) is phase 3.
ARG DESK_EXTRAS="--extra xlsx --extra db --extra api --extra mcp --extra llm --extra normalize --extra audit --extra pdf"

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    SAL_USE_VCLPLUGIN=svp \
    SOFFICE=/usr/bin/soffice \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/app/.venv/bin:$PATH

# fonts-vazirmatn: Vazirmatn (Persian); fonts-noto-core: Noto Naskh Arabic and Noto Sans Arabic; DejaVu as fallback.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      "libreoffice-calc-nogui=${LO_VERSION}" \
      "libreoffice-core-nogui=${LO_VERSION}" \
      fonts-dejavu-core fonts-noto-core fonts-vazirmatn fontconfig \
      ca-certificates tini \
 && (apt-get purge -y --auto-remove libreoffice-java-common default-jre-headless || true) \
 && rm -rf /var/lib/apt/lists/* \
 && fc-cache -f \
 && for f in "Vazirmatn" "Noto Naskh Arabic" "Noto Sans Arabic"; do \
      fc-list : family | grep -qi "$f" || { echo "font missing: $f"; exit 1; }; \
    done

COPY --from=uv /uv /usr/local/bin/uv
RUN uv python install "${PYTHON_VERSION}" \
 && chmod -R a+rX /opt/python

RUN groupadd --gid 10010 desk \
 && useradd --uid 10010 --gid 10010 --home-dir /home/desk --create-home --shell /usr/sbin/nologin desk

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY desk ./desk
COPY migrations ./migrations
# --frozen: exactly uv.lock, never re-resolved. --no-editable: the package is installed into the venv.
RUN uv sync --frozen --no-dev --no-editable --python "${PYTHON_VERSION}" ${DESK_EXTRAS} \
 && /app/.venv/bin/python -c "import desk, sqlalchemy, alembic, psycopg, fastapi, uvicorn, openpyxl, python_calamine, lxml" \
 && rm /usr/local/bin/uv

COPY --from=support desk_stub.py /opt/forge-office/desk_stub.py
RUN mkdir -p /opt/forge-office \
 && { echo "python=$(/app/.venv/bin/python -c 'import platform;print(platform.python_version())')"; \
      echo "libreoffice=$(dpkg-query -W -f='${Version}' libreoffice-calc-nogui)"; \
      echo "fonts-vazirmatn=$(dpkg-query -W -f='${Version}' fonts-vazirmatn)"; \
      echo "fonts-noto-core=$(dpkg-query -W -f='${Version}' fonts-noto-core)"; } > /opt/forge-office/versions \
 && cat /opt/forge-office/versions

USER 10010:10010
ENV HOME=/tmp
# Fails the build if LibreOffice cannot start headless as the runtime user.
RUN soffice -env:UserInstallation=file:///tmp/lo-probe --headless --version && rm -rf /tmp/lo-probe

HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD ["/app/.venv/bin/python", "-c", "import desk"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/.venv/bin/python", "/opt/forge-office/desk_stub.py", "api", "--port", "8790"]
