# Prueba en vivo 09 - I1 Interoperabilidad (JSON Canvas 1.0 + contrato OpenAPI 3.1)
# Responsable: Jhon Edison Prieto Artunduaga
# Requisito: stack arriba (docker compose up -d --build).
# Uso:
#   powershell -ExecutionPolicy Bypass -File ".\Pruebas en vivo\09-i1-interoperabilidad.ps1"            # stack Docker
#   powershell -ExecutionPolicy Bypass -File ".\Pruebas en vivo\09-i1-interoperabilidad.ps1" -EnProceso # sin Docker
#
# Igual que las pruebas k6 del P3, el cliente corre en un contenedor dentro de la red del borde
# (comparte la red de reverse-proxy): entra por HTTPS -> reverse-proxy -> gateway -> pizarra-api
# y el tiempo medido no incluye el reenvío de puertos de Docker Desktop en Windows.
param(
    [switch]$EnProceso,
    [string]$Proyecto = "collaboard"
)
$ErrorActionPreference = "Stop"
$RootDir = (Resolve-Path "$PSScriptRoot\..").Path

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host " PRUEBA EN VIVO 09 - I1 INTEROPERABILIDAD (JSON CANVAS 1.0 + OPENAPI 3.1)" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "Flujo:" -ForegroundColor Gray
Write-Host "  1. Descubre la interfaz: contrato OpenAPI 3.1 en /api/canvas/openapi.json." -ForegroundColor Gray
Write-Host "  2. Dibuja un tablero y lo exporta como archivo .canvas (estandar abierto)." -ForegroundColor Gray
Write-Host "  3. Valida el archivo contra el esquema JSON Canvas 1.0 independiente." -ForegroundColor Gray
Write-Host "  4. Ida y vuelta: exportar -> importar en otro tablero -> exportar = mismo documento." -ForegroundColor Gray
Write-Host "  5. Importa un archivo hecho en Obsidian Canvas y lo reexporta sin perdidas." -ForegroundColor Gray
Write-Host "  6. RBAC de S5: viewer exporta (200) pero no importa (403).`n" -ForegroundColor Gray

Push-Location $RootDir
try {
    if ($EnProceso) {
        $Salida = "docs/p4/evidencia/I1/en-proceso"
        python .\interoperability-tests\i1_jsoncanvas.py --evidence $Salida
    } else {
        $Salida = "docs/p4/evidencia/I1/despues"
        docker run --rm --network "container:$Proyecto-reverse-proxy-1" -v "${RootDir}:/CollaBoard" -w /CollaBoard python:3.12-slim `
            sh -c "pip install -q --disable-pip-version-check --root-user-action=ignore -r interoperability-tests/requirements.txt && python interoperability-tests/i1_jsoncanvas.py --mode live --base https://localhost --ca gateway/certs/ca.crt --evidence $Salida"
    }
    if ($LASTEXITCODE -ne 0) { throw "I1 con comprobaciones en FAIL (codigo $LASTEXITCODE)" }
    Write-Host "`nEvidencia en $Salida (el archivo ejemplo-exportado.canvas se abre en Obsidian)." -ForegroundColor Green
} finally {
    Pop-Location
}
