#!/usr/bin/env bash
# Prueba en vivo 07 - R2 Service Discovery (DNS-SD dinámico + failover sin 502)
# Uso: bash "Pruebas en vivo/07-r2-service-discovery.sh"
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "======================================================================"
echo " PRUEBA EN VIVO 07 - R2 SERVICE DISCOVERY (DNS-SD + FAILOVER SIN 502)"
echo "======================================================================"
echo "1. Verifica directivas DNS-SD (valid=5s) y proxy_next_upstream en reverse-proxy y gateway."
echo "2. Escala collaboration-api de 1 -> 2 réplicas y mide descubrimiento (<= 5 s)."
echo "3. Recrea el contenedor con cambio de IP sin reiniciar Nginx (0 errores)."
echo "4. Ejecuta docker kill sobre 1 de 2 réplicas a 20 req/s (0 % de 502 Bad Gateway)."
echo "5. Confirma 0 reinicios de reverse-proxy y gateway."
echo

cd "$ROOT_DIR"
python3 reliability-tests/r2_service_discovery.py \
  --service collaboration-api \
  --rate 20 \
  --duration 12 \
  --evidence docs/p4/evidencia/R2
