# Prueba en vivo 07 - R2 Service Discovery (DNS-SD dinámico + failover sin 502)
# Uso: powershell -ExecutionPolicy Bypass -File ".\Pruebas en vivo\07-r2-service-discovery.ps1"
$ErrorActionPreference = "Stop"
$RootDir = (Resolve-Path "$PSScriptRoot\..").Path

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host " PRUEBA EN VIVO 07 - R2 SERVICE DISCOVERY (DNS-SD + FAILOVER SIN 502)" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "Flujo:" -ForegroundColor Gray
Write-Host "  1. Verifica directivas DNS-SD (valid=5s) y proxy_next_upstream en reverse-proxy y gateway." -ForegroundColor Gray
Write-Host "  2. Escala collaboration-api de 1 -> 2 réplicas y mide descubrimiento (<= 5 s)." -ForegroundColor Gray
Write-Host "  3. Recrea el contenedor con cambio de IP sin reiniciar Nginx (0 errores)." -ForegroundColor Gray
Write-Host "  4. Ejecuta docker kill sobre 1 de 2 réplicas a 20 req/s (0 % de 502 Bad Gateway)." -ForegroundColor Gray
Write-Host "  5. Confirma 0 reinicios de reverse-proxy y gateway.`n" -ForegroundColor Gray

Push-Location $RootDir
try {
    python .\reliability-tests\r2_service_discovery.py --service collaboration-api --rate 20 --duration 12 --evidence .\docs\p4\evidencia\R2
} finally {
    Pop-Location
}
