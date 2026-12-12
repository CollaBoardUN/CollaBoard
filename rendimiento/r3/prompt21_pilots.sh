#!/usr/bin/env bash
# Prompt 21.1 — pilotos preliminares A0/A/B/C/D (rep 1, VUs 1, sin control de créditos Azure).
# Uso: bash prompt21_pilots.sh <raíz de estado p21-*>   (en tmux; checkpoints en <raíz>/stages/pilot-*)
set -Eeuo pipefail
umask 077
export PATH="$HOME/.local/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 COMPOSE_PARALLEL_LIMIT=2
cd "$HOME/CollaBoard"
root="$1"
[[ "$root" == "$HOME/.local/state/collaboard-r3/p21-"* && -d "$root" ]]
[[ "$(hostname -s)" == collaboard-r3 && "$(git branch --show-current)" == feat/p4-Marlon-tarea ]]
[[ "$(git rev-parse HEAD)" == c1557b80b43a3092bb347a975adeed18074e8212 ]]
exec 8>"$root/pilots.lock"
flock -n 8
P="$root/pilots"; R="$P/results"
mkdir -p "$P" "$R" "$root/stages" "$root/public"
exec >>"$root/public/pilots.log" 2>&1
trap 'rc=$?; printf "%s exit=%s\n" "$(date -u +%FT%TZ)" "$rc" >> "$root/public/pilots.exit"' EXIT
unset DOCKER_HOST DOCKER_CONTEXT COMPOSE_FILE COMPOSE_PROFILES COMPOSE_PROJECT_NAME COMPOSE_ENV_FILES
[[ -x "$root/security-venv/bin/python3" ]] && export PATH="$root/security-venv/bin:$PATH"
python3 -c 'import yaml' # PyYAML requerido por verify_model/isolate_control_volumes

base=c1557b80b43a3092bb347a975adeed18074e8212
URL=https://localhost:18443
GEN=2 OBS=3 SUT=0-1
bench=(docker compose -p p4r3cluster --env-file "$root/lab.env"
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3.yml -f "$root/loopback.yml" -f docker-compose.r3-benchmark.yml --profile pixels-ui)
integrated=(docker compose -p p4r3cluster --env-file "$root/lab.env"
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3.yml -f "$root/loopback.yml" --profile pixels-ui)
a_base=(docker compose -p p4r3control --env-file "$P/control.env"
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3-control.yml -f "$root/loopback.yml" --profile pixels-ui)
a0_root="$P/a0-src"
a0_base=(docker compose -p p4r3control --env-file "$P/a0.env"
  -f "$a0_root/docker-compose.yml" -f "$a0_root/notifications-module/compose.gateway.yml"
  -f "$PWD/rendimiento/r3/compose.a0.yml" --profile pixels-ui)

infra() {  # etapa obligatoria: aborta si falla
  local name="pilot-$1" log rc=0; shift
  [[ -f "$root/stages/$name.ok" ]] && { echo "SKIP $name"; return 0; }
  log=$(mktemp "$root/public/$name.XXXXXXXX.log")
  echo "START $(date -u +%FT%TZ) $name ${log##*/}"
  (set -Eeuo pipefail; "$@") >"$log" 2>&1 || rc=$?
  printf '%s %s %s %d\n' "$(date -u +%FT%TZ)" "$name" "${log##*/}" "$rc" >>"$root/public/checkpoints.tsv"
  (( rc == 0 )) && cp -- "$log" "$root/stages/$name.ok" || { echo "FAIL $name rc=$rc"; exit "$rc"; }
}

pilot() {  # corrida: se registra siempre, no aborta la serie
  local name="pilot-run-$1" log rc=0; shift
  [[ -f "$root/stages/$name.done" ]] && { echo "SKIP $name"; return 0; }
  log=$(mktemp "$root/public/$name.XXXXXXXX.log")
  echo "START $(date -u +%FT%TZ) $name ${log##*/}"
  taskset -c "$GEN" bash rendimiento/r3/run.sh "$@" >"$log" 2>&1 || rc=$?
  printf '%s %s %s %d\n' "$(date -u +%FT%TZ)" "$name" "${log##*/}" "$rc" >>"$root/public/checkpoints.tsv"
  printf '%s rc=%d %s\n' "$name" "$rc" "$(tail -1 "$log")" >>"$P/pilots.tsv"
  cp -- "$log" "$root/stages/$name.done"
}

make_env() {  # make_env <.env.example> <salida>
  python3 - "$1" "$2" <<'PY'
from pathlib import Path
from secrets import token_hex
import sys
src, out = map(Path, sys.argv[1:])
if out.exists():
    sys.exit(0)
values = {}
for line in src.read_text(encoding="utf-8").splitlines():
    if line and not line.startswith("#") and "=" in line:
        key, value = line.split("=", 1)
        values[key] = token_hex(28) if key.endswith(("_PASSWORD", "_SECRET", "_TOKEN")) else value
for key in ("COMPOSE_FILE", "COMPOSE_PATH_SEPARATOR"):
    values.pop(key, None)
values.update(GATEWAY_PORT="18088", GATEWAY_TLS_PORT="18443", PUBLIC_ORIGIN="https://localhost:18443",
              CHAT_ALLOWED_ORIGINS="https://localhost:18443", PUBLIC_PIXELS_URL="https://localhost:18443/pixels/")
with out.open("x", encoding="utf-8") as output:
    output.writelines(f"{k}={v}\n" for k, v in values.items())
PY
}

pin() {  # pin <cpuset> <compose array...>
  local cpus="$1"; shift
  "$@" ps -q | while IFS= read -r id; do [[ -z "$id" ]] || docker update --cpuset-cpus "$cpus" "$id" >/dev/null; done
  "$@" ps -q | xargs -r docker inspect --format '{{.Name}} cpuset={{.HostConfig.CpusetCpus}} nanocpus={{.HostConfig.NanoCpus}} mem={{.HostConfig.Memory}}'
}

roles() {  # roles <env> : exige PSS sano
  python3 - "$1" <<'PY'
import runpy, sys
from pathlib import Path
m = runpy.run_path("mongo/r3/prompt05-smoke.py")
s = m["Sandbox"](m["Docker"](None), m["read_env"](Path(sys.argv[1])))
s.verify()
r = s.roles()
print("ROLES", r)
assert sorted(r.values()) == ["PRIMARY", "SECONDARY", "SECONDARY"], r
PY
}

fixture_up() {  # fixture_up <cond> <ca> <observer-env> <compose array...>
  local cond="$1" ca="$2" obs="$3"; shift 3
  python3 rendimiento/r3/verify_model.py -- "$@"
  timeout 40m "$@" up -d --build --wait --wait-timeout 900
  "$@" ps -a
  "$@" images
  docker cp "$("$@" ps -q reverse-proxy):/etc/nginx/certs/ca.crt" "$ca"
  curl --fail -sS --max-time 10 --cacert "$ca" "$URL/healthz"; echo
  pin "$SUT" "$@"
  [[ -f "$obs" ]] || python3 rendimiento/r3/provision_observer.py --condition "$cond" \
    --env-file "$(env_of "$cond")" --out "$obs"
}
env_of() { case "$1" in A) echo "$P/control.env";; A0) echo "$P/a0.env";; *) echo "$root/lab.env";; esac; }

chat_fixture() {  # chat_fixture <ca> <dir>
  rm -f "$P/current-chat"
  python3 rendimiento/r3/chat_fixture.py --base "$URL" --ca "$1" --out "$2"
  ln -s "$2" "$P/current-chat"
}

series() {  # series <cond> <ca> <observer-env> <compose array...>  (pilotos no destructivos)
  local cond="$1" ca="$2" obs="$3" c
  local common=(--env-file "$(env_of "$cond")" --ca-file "$ca" --base-url "$URL" --observer-cpus "$OBS")
  infra "chat-$cond" chat_fixture "$ca" "$P/chat-$cond-$(date -u +%Y%m%dT%H%M%SZ)"
  c="$P/current-chat"
  local app=(--observer-env "$obs" --token-file "$c/fixture.token" --chat-board "$(cat "$c/fixture.board")"
             --drain-timeout 45 --preliminary-no-credit --vus 1 --rep 1)
  for probe in tls hop route; do
    pilot "$cond-gateway-$probe" "${common[@]}" --workload gateway --gateway-probe "$probe" \
      --condition "$cond" --vus 1 --rep 1 --evidence-dir "$R/$cond/gateway"
  done
  for workload in pixels chat; do
    pilot "$cond-$workload" "${common[@]}" "${app[@]}" --workload "$workload" --condition "$cond" \
      --evidence-dir "$R/$cond/piloto"
  done
  if [[ "$cond" == B ]]; then
    pilot B-pixels-without-stream "${common[@]}" "${app[@]}" --workload pixels --condition B --without-stream \
      --evidence-dir "$R/B/piloto-sin-stream"
    for spec in C:pixels C:chat D:pixels D:chat D:pixels2; do
      local fc="${spec%%:*}" wl="${spec##*:}"
      pilot "$fc-$wl" "${common[@]}" "${app[@]}" --allow-fault --workload "${wl%2}" --condition "$fc" \
        --evidence-dir "$R/$fc/piloto"
      infra "restore-after-$fc-$wl" restore_check
    done
  fi
}

restore_check() {
  local i
  for i in $(seq 1 24); do roles "$root/lab.env" && break; sleep 5; done
  roles "$root/lab.env"
  "${bench[@]}" ps -a -q | xargs -r docker inspect --format '{{.Name}} restart={{.RestartCount}} oom={{.State.OOMKilled}} status={{.State.Status}}'
}

# ---------- B, C, D (p4r3cluster) ----------
infra observer-image docker build -f rendimiento/r3/observer.Dockerfile -t collaboard-r3-observer:19 rendimiento/r3
infra B-up fixture_up B "$root/ca-B.crt" "$P/observer-B.env" "${bench[@]}"
series B "$root/ca-B.crt" "$P/observer-B.env"
infra B-stop "${bench[@]}" stop

# ---------- A (p4r3control, código resiliente, rs0 de un miembro) ----------
infra A-env make_env .env.example "$P/control.env"
a_volumes() { [[ -f "$P/volumes-a.yml" ]] || python3 rendimiento/r3/isolate_control_volumes.py --condition A --output "$P/volumes-a.yml" -- "${a_base[@]}"; }
infra A-volumes a_volumes
a=("${a_base[@]}" -f "$P/volumes-a.yml" -f docker-compose.r3-benchmark.yml)
infra A-up fixture_up A "$P/ca-A.crt" "$P/observer-A.env" "${a[@]}"
series A "$P/ca-A.crt" "$P/observer-A.env"
infra A-stop "${a[@]}" stop

# ---------- A0 (P4 original c1557b8, MongoDB standalone) ----------
a0_export() { rm -rf "$a0_root"; mkdir -p "$a0_root"; (umask 022; git archive "$base" | tar -x -C "$a0_root"); chmod -R go+rX "$a0_root"; }
infra A0-export a0_export
infra A0-env make_env "$a0_root/.env.example" "$P/a0.env"
a0_volumes() { [[ -f "$P/volumes-a0.yml" ]] || python3 rendimiento/r3/isolate_control_volumes.py --condition A0 --output "$P/volumes-a0.yml" -- "${a0_base[@]}"; }
infra A0-volumes a0_volumes
a0=("${a0_base[@]}" -f "$P/volumes-a0.yml" -f "$PWD/docker-compose.r3-benchmark.yml")
infra A0-up fixture_up A0 "$P/ca-A0.crt" "$P/observer-A0.env" "${a0[@]}"
series A0 "$P/ca-A0.crt" "$P/observer-A0.env"
infra A0-stop "${a0[@]}" stop

# ---------- Restauración del stack integrado ----------
restore_integrated() {
  timeout 18m "${integrated[@]}" up -d --no-build --wait --wait-timeout 900
  pin 0-3 "${integrated[@]}"
  restore_check
  curl --fail -sS --max-time 10 --cacert "$root/ca.crt" "$URL/healthz"; echo
  PYTHONPATH="$PWD/rendimiento/r3" timeout 110s python3 "$root/acceptance.py" --env "$root/lab.env" \
    --ca "$root/ca.crt" --fixture "$root/fixture-final-$(date +%s%N)"
  "${integrated[@]}" ps -a
  docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} RAM={{.MemUsage}} BLOCK={{.BlockIO}} NET={{.NetIO}}'
}
infra restore-integrated restore_integrated
echo "PILOTS END $(date -u +%FT%TZ)"
