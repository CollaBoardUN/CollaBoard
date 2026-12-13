#!/usr/bin/env bash
# P4 · A/B de la táctica "lecturas en el standby de R1" con la curva de rodilla.
#
# Sobre el MISMO stack (proyecto p4r1rodilla: R1 con replicación síncrona remote_apply y
# los datos de A0 restaurados) corre dos veces la fase A y solo cambia la táctica:
#   A1-r1-sin-lecturas : GET y escrituras en el primario (sistema antes del cambio)
#   A2-r1-con-lecturas : GET repartidos entre primario y standby (docker-compose.read-replicas.yml)
# Entre las dos solo se recrea collaboration-api; la base de datos no se toca.
#
# Requisitos previos (ver README.md de esta carpeta): stack p4r1rodilla levantado, R1 en
# sync (pg_stat_replication.sync_state = sync) y datos de A0 restaurados.
# Uso, desde la raíz del repo: bash rendimiento/rodilla/ab_lecturas.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../.."

BASE=(docker compose -p p4r1rodilla --env-file .env.example
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f rendimiento/load-balancer/compose.override.yml -f rendimiento/rodilla/compose.rodilla.yml
  -f r1/compose.replication.yml -f rendimiento/rodilla/compose.rodilla-r1.yml)
OUT=rendimiento/rodilla/resultados

flag() {
  for c in $("${BASE[@]}" "$@" ps collaboration-api --format '{{.Name}}'); do
    echo "  $c BOARD_DB_READ_REPLICAS_ENABLED=$(docker exec "$c" printenv BOARD_DB_READ_REPLICAS_ENABLED || echo '(sin definir)')"
  done
}

echo "== A1: lecturas solo en el primario"
"${BASE[@]}" up -d --wait --wait-timeout 600 --scale collaboration-api=3
flag
sleep 15  # el resolver del gateway renueva el DNS de las réplicas
mkdir -p "$OUT/A1-r1-sin-lecturas"
python rendimiento/rodilla/campana_rodilla.py --proyecto p4r1rodilla --r1 --fase A \
  --etiqueta A1-r1-sin-lecturas 2>&1 | tee "$OUT/A1-r1-sin-lecturas/campana-A.log"

echo "== A2: lecturas repartidas entre primario y standby"
"${BASE[@]}" -f docker-compose.read-replicas.yml up -d --wait --wait-timeout 600 \
  --scale collaboration-api=3 collaboration-api gateway
flag -f docker-compose.read-replicas.yml
sleep 15
mkdir -p "$OUT/A2-r1-con-lecturas"
python rendimiento/rodilla/campana_rodilla.py --proyecto p4r1rodilla --r1 --lecturas --fase A \
  --etiqueta A2-r1-con-lecturas 2>&1 | tee "$OUT/A2-r1-con-lecturas/campana-A.log"

echo "== Análisis"
python rendimiento/rodilla/analizar_rodilla.py A1-r1-sin-lecturas \
  "Curva de rendimiento de GET /api/boards · ×3 y R1, lecturas solo en el primario" > /dev/null
python rendimiento/rodilla/analizar_rodilla.py A2-r1-con-lecturas \
  "Curva de rendimiento de GET /api/boards · ×3 y R1, lecturas en primario + standby" > /dev/null
python rendimiento/rodilla/comparar_rodilla.py comparacion-lecturas "Rodilla antes y después de leer también del standby de R1" \
  "A1-r1-sin-lecturas=Lecturas solo en el primario" "A2-r1-con-lecturas=Lecturas en primario + standby"
echo "== A/B terminado"
