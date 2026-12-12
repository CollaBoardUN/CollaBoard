#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/.."
: "${R3_ENV_FILE:?archivo dotenv del fixture}"
: "${R3_TLS_OVERRIDE:?override del volumen TLS}"
: "${R3_CA_FILE:?CA del fixture}"
: "${R3_SECURITY_RESULTS:?directorio nuevo para evidencias}"
base="${R3_BASE_URL:-https://localhost:18443}"
http_base="${R3_HTTP_URL:-http://localhost:18088}"
export COMPOSE_PROJECT_NAME=p4r3cluster COMPOSE_PROFILES=pixels-ui
export COMPOSE_FILE="docker-compose.yml:notifications-module/compose.gateway.yml:docker-compose.r3.yml:$R3_TLS_OVERRIDE"
export COMPOSE_ENV_FILES="$R3_ENV_FILE"
export NODE_EXTRA_CA_CERTS="$R3_CA_FILE" BASE_URL="$base"
docker compose config --quiet
proxy_id=$(docker compose ps -q reverse-proxy)
gateway_id=$(docker compose ps -q gateway)
if [[ -z "$proxy_id" || -z "$gateway_id" ]]; then
  printf '%s\n' 'Arrancar el fixture normal antes de la regresión.' >&2
  exit 2
fi
for cid in "$proxy_id" "$gateway_id"; do
  mode=$(docker inspect --format '{{index .Config.Labels "org.collaboard.r3.benchmark"}}' "$cid")
  if [[ "$mode" == v1 ]]; then
    printf '%s\n' 'La regresión usa los límites normales del fixture.' >&2
    exit 2
  fi
done
mkdir -m 700 -- "$R3_SECURITY_RESULTS"
failed=0
check() {
  local label="$1"
  shift
  if [[ ",${R3_SECURITY_ONLY:-$label}," != *",$label,"* ]]; then
    return 0
  fi
  if timeout 12m "$@" > "$R3_SECURITY_RESULTS/$label.log" 2>&1; then
    printf '%s PASS\n' "$label"
  else
    printf '%s FAIL; consultar %s\n' "$label" "$R3_SECURITY_RESULTS/$label.log"
    failed=1
  fi
}
check S1 python3 security-tests/s1_tls.py \
  --base "$base" --http "$http_base" --ca "$R3_CA_FILE" --gateway "$proxy_id" \
  --evidence "$R3_SECURITY_RESULTS/s1"
# F06: el fixture publica el gateway en los puertos loopback del laboratorio, no en 8088/8443 por defecto.
lab_http_port="${http_base##*:}"; lab_http_port="${lab_http_port%%/*}"
lab_tls_port="${base##*:}"; lab_tls_port="${lab_tls_port%%/*}"
s2_args=(--allowed-ports "$lab_http_port,$lab_tls_port")
if [[ -n "${R3_S2_ONLY:-}" ]]; then
  s2_args+=(--only "$R3_S2_ONLY")
fi
check S2 node security-tests/s2_proxy.mjs --target "$base" --ca "$R3_CA_FILE" "${s2_args[@]}"
check S3 python3 security-tests/s3_segmentacion.py \
  --project p4r3cluster --topologia r3 --evidence "$R3_SECURITY_RESULTS/s3"
check S3-Mongo python3 security-tests/r3_mongo_cluster.py --project p4r3cluster
check S4 node security-tests/s4_sesion.mjs
check S5-policy python3 security-tests/s5_rbac.py --mode inprocess --evidence "$R3_SECURITY_RESULTS/s5-policy"
check S5-live python3 rendimiento/r3/chat_fixture.py --base "$base" --ca "$R3_CA_FILE"

if [[ ",${R3_SECURITY_ONLY:-S4-web}," != *",S4-web,"* ]]; then
  exit "$failed"
fi

# La prueba de refresh web ya existente espera un JWT de 5 s. Sólo afecta al fixture.
short_ttl="$R3_SECURITY_RESULTS/s4-web.override.yml"
cat > "$short_ttl" <<'YAML'
services:
  auth-api:
    environment:
      JWT_ACCESS_TTL: 5s
YAML
if (
  restore_auth() {
    timeout 2m docker compose up -d --no-deps --wait auth-api
  }
  trap 'rc=$?; restore_auth || rc=1; exit "$rc"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  COMPOSE_FILE="$COMPOSE_FILE:$(realpath "$short_ttl")" \
    timeout 2m docker compose up -d --no-deps --wait auth-api &&
    timeout 2m node security-tests/s4_web_refresh.mjs
) > "$R3_SECURITY_RESULTS/S4-web.log" 2>&1; then
  printf '%s\n' 'S4-web PASS'
else
  printf '%s\n' 'S4-web FAIL; consultar el log y comprobar la restauración de auth-api.'
  failed=1
fi
exit "$failed"
