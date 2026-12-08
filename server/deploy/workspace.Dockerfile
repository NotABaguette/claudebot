# The team machine: what every team's container runs.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash ca-certificates curl wget git git-lfs openssh-client tmux less vim-tiny nano \
      build-essential pkg-config python3 python3-pip python3-venv \
      ripgrep fd-find jq unzip zip xz-utils sqlite3 procps lsof iproute2 dnsutils \
  && rm -rf /var/lib/apt/lists/* \
  && ln -sf /usr/bin/fdfind /usr/local/bin/fd
# Node.js 22 LTS + corepack (pnpm/yarn)
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
  && apt-get install -y --no-install-recommends nodejs && rm -rf /var/lib/apt/lists/* \
  && corepack enable
RUN git config --system init.defaultBranch main \
  && git config --system user.name "Forge bot" \
  && git config --system user.email "bot@forge.local" \
  && printf 'set -g mouse on\nset -g history-limit 50000\nset -g default-terminal "xterm-256color"\n' > /etc/tmux.conf
WORKDIR /workspace
CMD ["sleep", "infinity"]
