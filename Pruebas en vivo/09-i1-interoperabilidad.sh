#!/usr/bin/env bash
# Prueba en vivo 09 - I1 Interoperabilidad (JSON Canvas 1.0 + contrato OpenAPI 3.1)
# Responsable: Jhon Edison Prieto Artunduaga
# Uso: ./Pruebas\ en\ vivo/09-i1-interoperabilidad.sh [--en-proceso]
# El cliente corre dentro de la red del borde (como las pruebas k6 del P3).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT="${COMPOSE_PROJECT_NAME:-collaboard}"

echo "======================================================================"
echo " PRUEBA EN VIVO 09 - I1 INTEROPERABILIDAD (JSON CANVAS 1.0 + OPENAPI 3.1)"
echo "======================================================================"

cd "$ROOT_DIR"
if [[ "${1:-}" == "--en-proceso" ]]; then
  python3 ./interoperability-tests/i1_jsoncanvas.py --evidence ./docs/p4/evidencia/I1/en-proceso
else
  docker run --rm --network "container:${PROJECT}-reverse-proxy-1" -v "$ROOT_DIR:/CollaBoard" -w /CollaBoard python:3.12-slim     sh -c "pip install -q --disable-pip-version-check --root-user-action=ignore -r interoperability-tests/requirements.txt && python interoperability-tests/i1_jsoncanvas.py --mode live --base https://localhost --ca gateway/certs/ca.crt --evidence docs/p4/evidencia/I1/despues"
fi
