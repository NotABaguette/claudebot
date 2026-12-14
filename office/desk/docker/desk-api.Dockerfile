# Forge Office Desk API (desk.api): /api/v1/health, /api/v1/ledger and the Office MCP tools at /mcp, on :8790.
#
# Build:  docker build -f office/desk/docker/desk-api.Dockerfile -t forge-office-desk:dev office/desk
# Run it next to Forge (office/deploy/compose.yaml, desk-api; or office/dev/compose.yaml for development). It holds
# no credentials of its own: Forge sends the Nextcloud account with each call (opened from its vault), and the
# Desk checks Forge's bearer token against the SHA-256 Forge writes to DATA_DIR/office/desk-access/token.sha256,
# mounted read-only at /run/forge-desk. Its only state is the office ledger in /var/lib/desk.

FROM python:3.12-slim-bookworm

ARG UV_VERSION=0.7.2

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    UV_LINK_MODE=copy \
    DESK_HOST=0.0.0.0 \
    DESK_PORT=8790 \
    DESK_LEDGER_PATH=/var/lib/desk/ledger.sqlite \
    DESK_TOKEN_SHA256_FILE=/run/forge-desk/token.sha256

RUN pip install --no-cache-dir "uv==${UV_VERSION}"
RUN useradd --create-home --uid 10002 desk && mkdir -p /var/lib/desk && chown desk /var/lib/desk

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY desk ./desk
RUN uv sync --frozen --no-dev --extra xlsx --extra pdf --extra api --extra mcp \
 && chown -R desk /app

USER desk
# Fails the build if the service cannot be imported.
RUN /app/.venv/bin/python -c "import desk.api.app"
EXPOSE 8790
HEALTHCHECK --interval=15s --timeout=5s --retries=5 --start-period=20s \
  CMD ["/app/.venv/bin/python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8790/api/v1/health', timeout=4).status == 200 else 1)"]
ENTRYPOINT ["/app/.venv/bin/python", "-m", "desk.api"]
