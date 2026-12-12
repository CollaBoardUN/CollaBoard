#!/usr/bin/env bash
# P4-R1 Cristian: 'demo' SOLO lee evidencia real, nunca detiene Docker.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
case "${1:-demo}" in
  demo)
    shift || true
    python3 r1/demo_R1.py "$@"
    ;;
  prepare)
    python3 reliability-tests/r1_replication_failover.py prepare-primary
    python3 reliability-tests/r1_replication_failover.py start-standby
    python3 reliability-tests/r1_replication_failover.py enable-sync
    ;;
  status)
    python3 reliability-tests/r1_replication_failover.py status
    ;;
  failover-lab)
    echo 'PELIGRO: detendrá la base primaria. Solo stack descartable.'
    [[ "${R1_LAB_CONFIRMO:-}" == "SI" ]] || { echo 'Defina R1_LAB_CONFIRMO=SI si comprende el impacto'; exit 2; }
    python3 reliability-tests/r1_replication_failover.py failover --lab-only --api "${@:2}"
    ;;
  s4)
    python3 reliability-tests/r1_replication_failover.py s4
    ;;
  *) echo 'Uso: 10-r1-replication.sh {demo [--auto]|prepare|status|failover-lab|s4}'; exit 2 ;;
esac
