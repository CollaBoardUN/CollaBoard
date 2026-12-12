#!/usr/bin/env bash
# P4/R1 Cristian: reproducible baseline -> replication -> security -> failover.
# DESTRUCTIVO only for disposable p4r1cristian project; never for shared team data.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ "${1:-}" != '--confirm-destroyable' || "${R1_LAB_CONFIRMO:-}" != 'SI' ]]; then
  echo "No se ejecutó nada. Use R1_LAB_CONFIRMO=SI bash r1/campana_completa_lab.sh --confirm-destroyable" >&2
  exit 2
fi
if [[ ! -f .env ]]; then
  cp .env.example .env
  echo 'AVISO: se creó .env local desde .env.example (solo credenciales de laboratorio).'
fi
export COMPOSE_PROJECT_NAME=p4r1cristian
export COMPOSE_FILE=docker-compose.yml:notifications-module/compose.gateway.yml:r1/compose.replication.yml
# Prevent port conflict with the team's default running project.
export GATEWAY_PORT=18088 GATEWAY_TLS_PORT=18443 PUBLIC_ORIGIN=https://localhost:18443
export BASE_URL=https://localhost:18443 R1_BASE_URL=https://localhost:18443
command -v docker >/dev/null || { echo 'Docker no disponible' >&2; exit 1; }
command -v node >/dev/null || { echo 'Node no disponible (S4)' >&2; exit 1; }
# Avoid running the destructive baseline against an already promoted/reused lab.
if docker compose ps -q board-db-replica 2>/dev/null | grep -q .; then
  echo 'Existe una réplica del laboratorio. No se reinicia un standby previamente promovido. Use un proyecto nuevo y desechable.' >&2
  exit 1
fi
mkdir -p docs/p4/evidencia/R1
echo '[R1 1/7] Validando configuración Compose de laboratorio...'
docker compose config --quiet
echo '[R1 2/7] Levantando únicamente el primario para baseline P3...'
docker compose up -d --wait board-db
python3 reliability-tests/r1_replication_failover.py baseline --lab-only
echo '[R1 3/7] Preparando credenciales WAL restringidas a net-board...'
python3 reliability-tests/r1_replication_failover.py prepare-primary
echo '[R1 4/7] Inicializando standby y sincronía WAL...'
python3 reliability-tests/r1_replication_failover.py start-standby
python3 reliability-tests/r1_replication_failover.py enable-sync
python3 reliability-tests/r1_replication_failover.py status
echo '[R1 5/7] Levantando el stack P4 completo con P1 a 3 réplicas...'
docker compose up -d --build --scale collaboration-api=3 --wait
echo '[R1 6/7] Revalidando seguridad S4 (10 casos)...'
python3 reliability-tests/r1_replication_failover.py s4
echo '[R1 7/7] Deteniendo primario, promoviendo standby, midiendo RPO y RTO REST...'
python3 reliability-tests/r1_replication_failover.py failover --lab-only --api
printf '\nIMPORTANTE: board-db permaneció detenido tras la promoción. NO lo reinicies sin reconfigurarlo como standby.\n'
echo 'Evidencia real: docs/p4/evidencia/R1/'
