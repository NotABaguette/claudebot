# The team machine: what every team's container runs.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
# Where packages come from. The defaults are the public sources, so a normal build is unchanged; an on-prem build
# points them at internal mirrors, e.g.
#   docker build --build-arg APT_MIRROR=http://apt.internal/ubuntu/ --build-arg PIP_INDEX_URL=http://pypi.internal/simple \
#     --build-arg PIP_TRUSTED_HOST=pypi.internal -t forge-workspace:latest -f deploy/workspace.Dockerfile deploy
# APT_MIRROR replaces every Ubuntu source (main and security). The Python index stays set in /etc/pip.conf.
ARG APT_MIRROR=
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=
RUN if [ -n "$APT_MIRROR" ]; then sed -i -E "s#^URIs: .*#URIs: $APT_MIRROR#" /etc/apt/sources.list.d/ubuntu.sources; fi
# Ubuntu's mirrors sometimes 404 for a few minutes while they sync: retry with fresh package lists.
RUN for i in 1 2 3 4 5; do \
      if apt-get update && apt-get install -y -o Acquire::Retries=3 --no-install-recommends \
          bash ca-certificates curl wget git git-lfs openssh-client tmux less vim-tiny nano \
          build-essential pkg-config python3 python3-pip python3-venv \
          ripgrep fd-find jq unzip zip xz-utils sqlite3 procps lsof iproute2 dnsutils poppler-utils; then ok=1; break; fi; \
      echo "apt failed (try $i), retrying in 30s"; sleep 30; \
    done; [ "${ok:-}" = 1 ] \
  && rm -rf /var/lib/apt/lists/* \
  && ln -sf /usr/bin/fdfind /usr/local/bin/fd
# Node.js 22 LTS + corepack (pnpm/yarn)
RUN for i in 1 2 3 4 5; do \
      if curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && apt-get install -y -o Acquire::Retries=3 --no-install-recommends nodejs; then ok=1; break; fi; \
      echo "node install failed (try $i), retrying in 30s"; sleep 30; \
    done; [ "${ok:-}" = 1 ] \
  && rm -rf /var/lib/apt/lists/* \
  && corepack enable
# Data libraries for workbooks and documents, baked in: a bot's own pip install waits for approval and is lost when
# the machine is recreated. Pinned, with their dependencies, and wheels only, so nothing is compiled here.
RUN printf '[global]\nindex-url = %s\n' "$PIP_INDEX_URL" > /etc/pip.conf \
  && if [ -n "$PIP_TRUSTED_HOST" ]; then printf 'trusted-host = %s\n' "$PIP_TRUSTED_HOST" >> /etc/pip.conf; fi \
  && python3 -m pip install --no-cache-dir --break-system-packages --root-user-action=ignore --only-binary=:all: \
       pandas==2.2.3 numpy==2.1.3 python-dateutil==2.9.0.post0 six==1.16.0 pytz==2024.2 tzdata==2024.2 \
       openpyxl==3.1.5 et-xmlfile==2.0.0 \
       python-calamine==0.3.1 packaging==24.2 \
       defusedxml==0.7.1 \
       lxml==5.3.0 \
  && python3 -c "import pandas, openpyxl, python_calamine, defusedxml, lxml"
RUN git config --system init.defaultBranch main \
  && git config --system user.name "Forge bot" \
  && git config --system user.email "bot@forge.local" \
  && printf 'set -g mouse on\nset -g history-limit 50000\nset -g default-terminal "xterm-256color"\n' > /etc/tmux.conf
WORKDIR /workspace
CMD ["sleep", "infinity"]
