#!/usr/bin/env bash
# Prueba en vivo 08 - R4 Circuit Breaker + Bulkhead + Graceful Degradation (PEP <-> PDP)
# Uso: ./Pruebas\ en\ vivo/08-r4-circuit-breaker.sh [--live-docker]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "============================================================================"
echo " PRUEBA EN VIVO 08 - R4 CIRCUIT BREAKER + BULKHEAD + STALE-WHILE-ERROR"
echo " Responsable: David Eduardo Calderón Parra"
echo "============================================================================"

cd "$ROOT_DIR"

if [[ "${1:-}" == "--live-docker" ]]; then
  python3 ./reliability-tests/r4_circuit_breaker.py --mode http --base-url "${BASE_URL:-https://localhost:8443}" --evidence ./docs/p4/evidencia/R4/live-docker
else
  python3 ./reliability-tests/r4_circuit_breaker.py --evidence ./docs/p4/evidencia/R4/despues
fi

python3 ./security-tests/s5_rbac.py --mode inprocess --evidence ./docs/p4/evidencia/R4/s5-regresion
echo "DEMOSTRACIÓN R4 + REGRESIÓN S5 COMPLETADA CON ÉXITO (100% OK)."
