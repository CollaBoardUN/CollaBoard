#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export PATH="$HOME/.local/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
cd "$HOME/CollaBoard"
root="$1"
[[ "$root" == "$HOME/.local/state/collaboard-r3/p21-"* && -d "$root" ]]
[[ "$(hostname -s)" == collaboard-r3 && "$(git branch --show-current)" == feat/p4-Marlon-tarea ]]
[[ "$(git rev-parse HEAD)" == c1557b80b43a3092bb347a975adeed18074e8212 ]]
[[ -f "$root/stages/health.ok" ]]
exec 9>"$root/lock"
flock -n 9
exec >>"$root/public/validation.log" 2>&1
trap 'rc=$?; printf "%s exit=%s\n" "$(date -u +%FT%TZ)" "$rc" >> "$root/public/validation.exit"' EXIT

export R3_ENV_FILE="$root/lab.env" R3_TLS_OVERRIDE="$root/loopback.yml" R3_CA_FILE="$root/ca.crt"
export R3_BASE_URL=https://localhost:18443 R3_HTTP_URL=http://localhost:18088
export COMPOSE_PROJECT_NAME=p4r3cluster COMPOSE_PROFILES=pixels-ui
export COMPOSE_FILE="docker-compose.yml:notifications-module/compose.gateway.yml:docker-compose.r3.yml:$R3_TLS_OVERRIDE"
export COMPOSE_ENV_FILES="$R3_ENV_FILE"
unset DOCKER_HOST DOCKER_CONTEXT
mkdir -p "$root/security"

run_stage() {
  local name="$1" rc=0 log
  shift
  if [[ -f "$root/stages/$name.ok" ]]; then
    printf 'SKIP %s (checkpoint)\n' "$name"
    return 0
  fi
  log=$(mktemp "$root/public/$name.XXXXXXXX.log")
  printf 'START %s %s %s\n' "$(date -u +%FT%TZ)" "$name" "${log##*/}"
  "$@" >"$log" 2>&1 || rc=$?
  printf '%s %s %s %d\n' "$(date -u +%FT%TZ)" "$name" "${log##*/}" "$rc" >>"$root/public/checkpoints.tsv"
  if (( rc == 0 )); then cp -- "$log" "$root/stages/$name.ok"; fi
  return "$rc"
}

acceptance() {
  PYTHONPATH="$PWD/rendimiento/r3" timeout 110s python3 "$root/acceptance.py" --env "$R3_ENV_FILE" --ca "$R3_CA_FILE" \
    --fixture "$root/fixture-$(date +%s%N)"
}

deps() {
  python3 -m venv "$root/security-venv" || return
  timeout 150s "$root/security-venv/bin/python3" -m pip --disable-pip-version-check install \
    PyYAML -r colaboracion-module/requirements-dev.txt -r pizarra-module/pizarra-backend/requirements-dev.txt
}

scenario() {
  local name="$1"
  local result="$root/security/$name-$(date +%s%N)"
  R3_SECURITY_ONLY="$name" R3_SECURITY_RESULTS="$result" R3_S2_ONLY=K01,K02,K03,K04,K05,F01,F02,F03,F04,F05,F06 \
    bash security-tests/r3_regression.sh
  local rc=$? target
  if [[ -f "$result/$name.log" ]]; then
    target=$(mktemp "$root/public/$name.detail.XXXXXXXX.log")
    cp -- "$result/$name.log" "$target"
  fi
  return "$rc"
}

rust() {
  local network=p4r3cluster_net-mongo node
  [[ "$(docker network inspect --format '{{index .Labels "com.docker.compose.project"}} {{.Internal}}' "$network")" == "p4r3cluster true" ]] || return 2
  node=$(docker compose ps -q pixels-api) || return
  [[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}}' "$node")" == "p4r3cluster pixels-api" ]] || return 2
  timeout 240s docker build --target builder -t collaboard-r3-p21-pixels-tests \
    -f pixels-module/pixel-backend/Dockerfile.r3 pixels-module || return
  local uri
  uri=$(docker inspect "$node" | python3 -c 'import json,sys; print(next(v.split("=",1)[1] for v in json.load(sys.stdin)[0]["Config"]["Env"] if v.startswith("PIXELS_MONGO_URI=")))') || return
  [[ "$uri" == mongodb://* && "$uri" == *"replicaSet=rs0"* ]] || return 2
  R3_PIXELS_MONGO_URI="$uri" timeout 300s docker run --rm --name p4r3cluster-r3-p21-pixels-tests \
    --label org.collaboard.r3.pilot=p21 --cpus 2 --memory 3g --network "$network" \
    -e R3_PIXELS_MONGO_URI collaboard-r3-p21-pixels-tests sh -ec '
      cargo test --offline --locked --release -j 2 -- --test-threads=1
      cargo test --offline --locked --release -j 2 rs0_replay_and_stale_write -- --ignored --test-threads=1
      cargo test --offline --locked --release -j 2 single_flush_confirms -- --ignored --test-threads=1'
}

result=0
run_stage acceptance acceptance || result=1
run_stage security-deps deps || result=1
if [[ -f "$root/stages/security-deps.ok" ]]; then
  export PATH="$root/security-venv/bin:$PATH"
fi
for name in S1 S2 S3 S3-Mongo S4 S5-policy S5-live S4-web; do
  run_stage "$name" scenario "$name" || result=1
done
run_stage rust rust || result=1
docker compose ps -a -q | xargs -r docker inspect --format '{{.Name}} restart={{.RestartCount}} oom={{.State.OOMKilled}} status={{.State.Status}}' > "$root/public/final-containers.txt"
docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} RAM={{.MemUsage}} BLOCK={{.BlockIO}}' > "$root/public/final-resources.txt"
exit "$result"
