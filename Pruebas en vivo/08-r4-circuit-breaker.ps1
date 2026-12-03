# Prueba en vivo 08 - R4 Circuit Breaker + Bulkhead + Graceful Degradation (PEP <-> PDP)
# Uso rápido (in-process reproducible + regresión S5):
#   powershell -ExecutionPolicy Bypass -File ".\Pruebas en vivo\08-r4-circuit-breaker.ps1"
# Uso contra stack Docker Compose activo (docker compose stop/start collaboration-api):
#   powershell -ExecutionPolicy Bypass -File ".\Pruebas en vivo\08-r4-circuit-breaker.ps1" -LiveDocker

param(
    [switch]$LiveDocker,
    [string]$BaseUrl = "https://localhost:8443"
)

$ErrorActionPreference = "Stop"
$RootDir = (Resolve-Path "$PSScriptRoot\..").Path

Write-Host "============================================================================" -ForegroundColor Cyan
Write-Host " PRUEBA EN VIVO 08 - R4 CIRCUIT BREAKER + BULKHEAD + STALE-WHILE-ERROR" -ForegroundColor Cyan
Write-Host " Responsable: David Eduardo Calderón Parra" -ForegroundColor Cyan
Write-Host "============================================================================" -ForegroundColor Cyan
Write-Host "Flujo demostrado:" -ForegroundColor Gray
Write-Host "  1. Verifica configuración de Timeout (0.8s), Circuit Breaker, Bulkhead (16) y Stale TTL (30s)." -ForegroundColor Gray
Write-Host "  2. Valida telemetría interna protegida por X-Service-Token (/internal/*/circuit-breaker)." -ForegroundColor Gray
Write-Host "  3. Comprueba que denegaciones legítimas 403/404 NO abren el circuito." -ForegroundColor Gray
Write-Host "  4. Inyecta caída/bloqueo en collaboration-api (PDP): apertura CLOSED -> OPEN en 3 fallos." -ForegroundColor Gray
Write-Host "  5. Mide ráfaga de 20 solicitudes en OPEN: 0 llamadas HTTP al PDP y latencia PEP < 0.1 ms." -ForegroundColor Gray
Write-Host "  6. Demuestra 0 falsos cierres 4403 en WebSockets activos + lectura degradada 200 OK" -ForegroundColor Gray
Write-Host "     y bloqueo Fail-Closed (503 / pdp_degraded) en mutaciones." -ForegroundColor Gray
Write-Host "  7. Verifica autorrecuperación OPEN -> HALF_OPEN -> CLOSED y regresión S5 (144/144 OK).`n" -ForegroundColor Gray

Push-Location $RootDir
try {
    if ($LiveDocker) {
        Write-Host "[1/2] Ejecutando R4 en vivo contra Docker Compose ($BaseUrl)..." -ForegroundColor Yellow
        python .\reliability-tests\r4_circuit_breaker.py --mode http --base-url $BaseUrl --evidence .\docs\p4\evidencia\R4\live-docker
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Host "[1/2] Ejecutando suite completa R4 (10 comprobaciones)..." -ForegroundColor Yellow
        python .\reliability-tests\r4_circuit_breaker.py --evidence .\docs\p4\evidencia\R4\despues
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }

    Write-Host "`n[2/2] Ejecutando regresión obligatoria de Seguridad S5 (RBAC + Authorizer)..." -ForegroundColor Yellow
    python .\security-tests\s5_rbac.py --mode inprocess --evidence .\docs\p4\evidencia\R4\s5-regresion
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "`nDEMOSTRACIÓN R4 + REGRESIÓN S5 COMPLETADA CON ÉXITO (100% OK)." -ForegroundColor Green
} finally {
    Pop-Location
}
