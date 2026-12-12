#!/usr/bin/env bash
# Instalación revisable para Ubuntu 24.04. --admin requiere sudo explícito.
set -euo pipefail
umask 022
. /etc/os-release
if [[ "$ID" != ubuntu || "$VERSION_ID" != 24.04 || "$(dpkg --print-architecture)" != amd64 ]]; then
  printf '%s\n' 'Este instalador está preparado para Ubuntu 24.04 amd64.' >&2
  exit 2
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
fetch() {
  curl --fail --silent --show-error --location --proto '=https' \
    --connect-timeout 10 --max-time 180 --retry 2 "$1" -o "$2"
}

verified_binary() {
  local source="$1" digest="$2" dest="$3" member="$4"
  local artifact="$work/download" binary="$work/binary"
  fetch "$source" "$artifact"
  printf '%s  %s\n' "$digest" "$artifact" | sha256sum --check --status
  if [[ "$member" ]]; then
    tar -xOf "$artifact" "$member" > "$binary"
  else
    cp -- "$artifact" "$binary"
  fi
  if [[ -e "$dest" || -L "$dest" ]]; then
    if [[ -L "$dest" ]] || ! cmp -s -- "$dest" "$binary"; then
      printf 'Archivo existente de procedencia distinta: %s\n' "$dest" >&2
      exit 2
    fi
  else
    install -m 0755 -- "$binary" "$dest"
  fi
}

case "${1-}" in
  --admin)
    if (( EUID != 0 )); then
      printf '%s\n' 'Ejecutar personalmente con sudo desde la sesión SSH interactiva.' >&2
      exit 2
    fi
    for package in docker.io docker-compose docker-compose-v2 docker-doc podman-docker containerd runc; do
      status=$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)
      if [[ "$status" == installed ]]; then
        printf 'Paquete en conflicto, revisar antes de continuar: %s\n' "$package" >&2
        exit 2
      fi
    done
    apt-get update
    apt-get install -y --no-remove ca-certificates curl gnupg git python3 python3-venv \
      python3-yaml jq openssl htop sysstat tmux util-linux iproute2 procps xz-utils
    install -d -m 0755 /etc/apt/keyrings
    fetch https://download.docker.com/linux/ubuntu/gpg "$work/docker.asc"
    install -d -m 0700 "$work/gnupg"
    fingerprint=$(gpg --batch --homedir "$work/gnupg" --show-keys --with-colons "$work/docker.asc" |
      awk -F: '$1=="fpr" && !seen++ {print $10}')
    if [[ "$fingerprint" != 9DC858229FC7DD38854AE2D88D81803C0EBFCD88 ]]; then
      printf '%s\n' 'Huella inesperada de la clave oficial de Docker.' >&2
      exit 2
    fi
    cat > "$work/docker.sources" <<'EOF'
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docker.asc
EOF
    for pair in "docker.asc:/etc/apt/keyrings/docker.asc" "docker.sources:/etc/apt/sources.list.d/docker.sources"; do
      target="${pair#*:}"
      source="$work/${pair%%:*}"
      if [[ -e "$target" || -L "$target" ]]; then
        if [[ -L "$target" ]] || ! cmp -s -- "$source" "$target"; then
          printf 'Revisar configuración existente antes de continuar: %s\n' "$target" >&2
          exit 2
        fi
      else
        install -m 0644 -- "$source" "$target"
      fi
    done
    apt-get update
    apt-get install -y --no-remove \
      docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    systemctl enable --now docker
    compose_version=$(docker compose version --short)
    dpkg --compare-versions "${compose_version#v}" ge 2.24.4
    docker version
    docker buildx version
    docker compose version
    docker info --format 'CPUs={{.NCPU}} RAM={{.MemTotal}} Driver={{.Driver}} Cgroup={{.CgroupVersion}}'
    timeout 150s docker run --rm hello-world
    dpkg-query -W -f='${Package}\t${Version}\n' docker-ce docker-ce-cli containerd.io \
      docker-buildx-plugin docker-compose-plugin git python3 python3-venv python3-yaml \
      curl jq openssl ca-certificates htop sysstat tmux util-linux
    ;;
  --user-tools)
    if (( EUID == 0 )); then
      printf '%s\n' 'Ejecutar esta opción como el usuario de laboratorio.' >&2
      exit 2
    fi
    umask 077
    install -d -m 0700 "$HOME/.local/bin" "$HOME/.local/state/collaboard-r3"
    verified_binary \
      https://nodejs.org/dist/v22.24.0/node-v22.24.0-linux-x64.tar.xz \
      d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2 \
      "$HOME/.local/bin/node" node-v22.24.0-linux-x64/bin/node
    verified_binary \
      https://github.com/grafana/k6/releases/download/v0.54.0/k6-v0.54.0-linux-amd64.tar.gz \
      c7f03434854f837b6790ee81572e4b0f955241974c79a43cbb9f8d0fef069589 \
      "$HOME/.local/bin/k6" k6-v0.54.0-linux-amd64/k6
    verified_binary \
      https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64 \
      ed1917fb54db184192ea9d0717bcd59e3662ea79db48bff36d3475516c480a6b \
      "$HOME/.local/state/collaboard-r3/compose-2.32.4" ""
    "$HOME/.local/bin/node" --version
    "$HOME/.local/bin/k6" version
    "$HOME/.local/state/collaboard-r3/compose-2.32.4" version
    ;;
  *)
    printf 'Uso: %s --admin | --user-tools\n' "$0" >&2
    exit 2
    ;;
esac
