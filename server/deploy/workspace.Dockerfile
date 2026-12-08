# The team machine: what every team's container runs.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
# Ubuntu's mirrors sometimes 404 for a few minutes while they sync: retry with fresh package lists.
RUN for i in 1 2 3 4 5; do \
      if apt-get update && apt-get install -y -o Acquire::Retries=3 --no-install-recommends \
          bash ca-certificates curl wget git git-lfs openssh-client tmux less vim-tiny nano \
          build-essential pkg-config python3 python3-pip python3-venv \
          ripgrep fd-find jq unzip zip xz-utils sqlite3 procps lsof iproute2 dnsutils; then ok=1; break; fi; \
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
RUN git config --system init.defaultBranch main \
  && git config --system user.name "Forge bot" \
  && git config --system user.email "bot@forge.local" \
  && printf 'set -g mouse on\nset -g history-limit 50000\nset -g default-terminal "xterm-256color"\n' > /etc/tmux.conf
WORKDIR /workspace
CMD ["sleep", "infinity"]
