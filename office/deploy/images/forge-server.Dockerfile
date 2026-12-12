# syntax=docker/dockerfile:1.7
# forge-server for Forge Office (PLAN.md R4.2, U1): Node 22, the built server and web app, the Docker CLI.
#
# Build (Build-Bundle.ps1 does this; BuildKit is required for the named context):
#   docker build -f office/deploy/images/forge-server.Dockerfile \
#     --build-context support=office/deploy/images/support -t forge-server:<version> server
#
# Dependencies come from server/package-lock.json (`npm ci`); nothing is resolved at run time. The runtime layout
# matches install.sh's /opt/forge/server (dist/, src/seed via ../src, migrations/, node_modules/), so Forge's
# relative paths hold.
#
# The container runs as uid 0 on purpose (see office/deploy/README.md, "forge-server in a container"): it drives the
# host's Docker daemon, which is root-equivalent whatever the uid, and it edits files that team machines create as
# root under /srv/forge. compose.yaml drops every capability except CHOWN, DAC_OVERRIDE and FOWNER and sets
# no-new-privileges.

ARG NODE_IMAGE=node:22-bookworm-slim
ARG DOCKER_CLI_IMAGE=docker:28-cli

FROM ${DOCKER_CLI_IMAGE} AS dockercli

FROM ${NODE_IMAGE} AS build
# node-pty (optional dependency, the web terminal) compiles a native addon
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 make g++ \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY tsconfig.json tsconfig.build.json ./
COPY src ./src
COPY web ./web
COPY migrations ./migrations
RUN npm run build \
 && npm prune --omit=dev --no-audit --no-fund \
 && test -f dist/main.js && test -f dist/web/index.html

FROM ${NODE_IMAGE}
ENV NODE_ENV=production \
    LANG=C.UTF-8 \
    FORGE_RUNTIME=docker \
    FORGE_DATA_DIR=/srv/forge \
    FORGE_HOST=127.0.0.1 \
    FORGE_PORT=8787 \
    FORGE_ENV_FILE=/srv/forge/config/forge.env
# openssl: the egress proxy's CA (egress.ts); git: policy checks and packs; tini: signals and zombie reaping
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates openssl git tini \
 && rm -rf /var/lib/apt/lists/*
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
WORKDIR /opt/forge/server
COPY --from=build /src/package.json /src/package-lock.json ./
COPY --from=build /src/node_modules ./node_modules
COPY --from=build /src/dist ./dist
COPY --from=build /src/src ./src
COPY --from=build /src/migrations ./migrations
COPY --from=support forge-healthcheck.mjs /opt/forge-office/forge-healthcheck.mjs
# Fails the build if the Docker CLI or the agent binary Forge hands to team machines is missing.
RUN docker --version \
 && node -e "const {createRequire}=require('node:module');const r=createRequire('/opt/forge/server/package.json');const p='@anthropic-ai/claude-agent-sdk-linux-'+process.arch;require('node:fs').accessSync(require('node:path').join(require('node:path').dirname(r.resolve(p+'/package.json')),'claude'))" \
 && mkdir -p /srv/forge
USER 0:0
HEALTHCHECK --interval=15s --timeout=10s --start-period=60s --retries=5 CMD ["node", "/opt/forge-office/forge-healthcheck.mjs"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["node", "/opt/forge/server/dist/main.js"]
