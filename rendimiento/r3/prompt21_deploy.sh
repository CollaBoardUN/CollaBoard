#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export PATH="$HOME/.local/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 COMPOSE_PARALLEL_LIMIT=2
cd "$HOME/CollaBoard"
root="$1"
[[ "$root" == "$HOME/.local/state/collaboard-r3/p21-"* && -d "$root" ]]
[[ "$(hostname -s)" == collaboard-r3 && "$(git branch --show-current)" == feat/p4-Marlon-tarea ]]
[[ "$(git rev-parse HEAD)" == c1557b80b43a3092bb347a975adeed18074e8212 ]]
exec 9>"$root/lock"
flock -n 9
mkdir -p "$root/stages" "$root/public"
exec >>"$root/public/session.log" 2>&1
trap 'rc=$?; printf "%s exit=%s\n" "$(date -u +%FT%TZ)" "$rc" >> "$root/public/session.exit"' EXIT

export R3_ENV_FILE="$root/lab.env" R3_TLS_OVERRIDE="$root/loopback.yml" R3_CA_FILE="$root/ca.crt"
export R3_BASE_URL=https://localhost:18443 R3_HTTP_URL=http://localhost:18088
export COMPOSE_PROJECT_NAME=p4r3cluster COMPOSE_PROFILES=pixels-ui
export COMPOSE_FILE="docker-compose.yml:notifications-module/compose.gateway.yml:docker-compose.r3.yml:$R3_TLS_OVERRIDE"
export COMPOSE_ENV_FILES="$R3_ENV_FILE"
unset DOCKER_HOST DOCKER_CONTEXT

stage() {
  local name="$1" rc=0 log
  shift
  if [[ -f "$root/stages/$name.ok" ]]; then
    printf 'SKIP %s (checkpoint)\n' "$name"
    return
  fi
  log=$(mktemp "$root/public/$name.XXXXXXXX.log")
  printf 'START %s %s %s\n' "$(date -u +%FT%TZ)" "$name" "${log##*/}"
  if (set -e; "$@") >"$log" 2>&1; then rc=0; else rc=$?; fi
  printf '%s %s %s %d\n' "$(date -u +%FT%TZ)" "$name" "${log##*/}" "$rc" >>"$root/public/checkpoints.tsv"
  if (( rc == 0 )); then
    cp -- "$log" "$root/stages/$name.ok"
  fi
  return "$rc"
}

prepare() {
  docker ps --format '{{.Names}} {{.Ports}}'
  python3 - "$R3_ENV_FILE" "$R3_TLS_OVERRIDE" <<'PY'
from pathlib import Path
from secrets import token_hex
import sys

env, overlay = map(Path, sys.argv[1:])
if not env.exists():
    values = {}
    for line in Path(".env.example").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key] = token_hex(28) if key.endswith(("_PASSWORD", "_SECRET", "_TOKEN")) else value
    values.pop("COMPOSE_FILE", None)
    values.pop("COMPOSE_PATH_SEPARATOR", None)
    values.update(GATEWAY_PORT="18088", GATEWAY_TLS_PORT="18443", PUBLIC_ORIGIN="https://localhost:18443",
                  CHAT_ALLOWED_ORIGINS="https://localhost:18443", PUBLIC_PIXELS_URL="https://localhost:18443/pixels/")
    with env.open("x", encoding="utf-8") as output:
        output.writelines(f"{key}={value}\n" for key, value in values.items())
if not overlay.exists():
    with overlay.open("x", encoding="utf-8") as output:
        output.write("""services:
  reverse-proxy:
    ports: !override
      - "127.0.0.1:18088:80"
      - "127.0.0.1:18443:443"
    volumes:
      - fixture_tls:/etc/nginx/certs
volumes:
  fixture_tls:
""")
PY
  docker compose config --quiet || return
  docker compose config --services || return
  docker compose config --format json | python3 -c '
import json,sys
d=json.load(sys.stdin)
assert d["name"]=="p4r3cluster"
assert d["networks"]["net-mongo"]["internal"]
for name,service in d["services"].items():
    for port in service.get("ports",[]):
        assert name in {"reverse-proxy","rabbitmq"} and port.get("host_ip")=="127.0.0.1", name
for name in ("pixels-nosqldb","mongo-node-2","mongo-node-3"):
    assert not d["services"][name].get("ports")
print("PASS bindings exclusivamente loopback e interno MongoDB")
' || return
  free -h
  df -h .
}

build() {
  timeout 35m docker compose --progress plain build
}

start() {
  timeout 18m docker compose up -d --no-build --wait --wait-timeout 900 || {
    local rc=$?
    docker compose ps -a >&2
    return "$rc"
  }
  docker compose ps -a
}

health() {
  local container
  container=$(docker compose ps -q reverse-proxy) || return
  [[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$container")" == p4r3cluster ]] || return
  docker cp "$container:/etc/nginx/certs/ca.crt" "$R3_CA_FILE" || return
  curl --fail --silent --show-error --max-time 10 --cacert "$R3_CA_FILE" "$R3_BASE_URL/healthz" || return
  docker compose ps -a
  docker compose images --format json
  docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} RAM={{.MemUsage}} BLOCK={{.BlockIO}}'
  docker compose ps -a -q | xargs -r docker inspect --format '{{.Name}} restart={{.RestartCount}} oom={{.State.OOMKilled}} status={{.State.Status}}'
  free -h
  df -h .
  vmstat -w 1 3
}

stage prepare prepare
stage build build
stage start start
stage health health
