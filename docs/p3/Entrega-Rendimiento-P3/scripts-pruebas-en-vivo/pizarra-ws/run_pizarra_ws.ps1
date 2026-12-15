# Ejecuta el barrido de concurrencia WebSocket de pizarra-api (/ws/boards/{id}?token=JWT)
# Niveles: 1, 10, 25, 50, 100, 150, 200, 300, 500 VUs (20s cada uno)
param(
    [int[]]$Levels = @(1, 10, 25, 50, 100, 150, 200, 300, 500),
    [int]$DurationS = 20,
    [int]$CooldownS = 6,
    [double]$StopOnErrorPct = 20,
    [string]$Project = "collaboard"
)

$ErrorActionPreference = "Stop"
$RootDir = (Resolve-Path "$PSScriptRoot\..\..").Path
$OutDir = Join-Path $PSScriptRoot "resultados"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host " ANALISIS DE CONCURRENCIA WEBSOCKET - PIZARRA-API (k6)" -ForegroundColor Cyan
Write-Host "==================================================================" -ForegroundColor Cyan
Write-Host "Niveles: $($Levels -join ', ') VUs | Ventana: ${DurationS}s`n" -ForegroundColor Gray

Write-Host "[1/3] Levantando stack P3 con 1 CPU en pizarra-api/gateway y LIMIT_CONN_WS_PER_IP=10000..." -ForegroundColor Yellow
docker compose -p $Project `
    -f "$RootDir\docker-compose.yml" `
    -f "$RootDir\notifications-module\compose.gateway.yml" `
    -f "$PSScriptRoot\compose.pizarra.yml" `
    up -d --wait

$NetName = "${Project}_edge"
$seedEmail = "pizarra-ws-bench@example.invalid"
$seedPass = "PizarraWsBench2026!"

Write-Host "[2/3] Creando usuario y tablero de prueba por HTTPS..." -ForegroundColor Yellow
$seedPy = @"
import json, urllib.request, urllib.error, ssl
ctx = ssl._create_unverified_context()
base = 'https://gateway'
def req(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {'Accept': 'application/json'}
    if data is not None: headers['Content-Type'] = 'application/json'
    if token: headers['Authorization'] = f'Bearer {token}'
    r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, context=ctx, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

st, data = req('POST', '/api/auth/register', {'email': '$seedEmail', 'name': 'Pizarra WS Bench', 'password': '$seedPass', 'confirm_password': '$seedPass'})
if st not in (200, 201):
    st, data = req('POST', '/api/auth/login', {'email': '$seedEmail', 'password': '$seedPass'})
    assert st == 200, f'Login failed: {st} {data}'
token = data['access_token']
st, boards = req('GET', '/api/boards', token=token)
assert st == 200
target = next((b for b in boards if b['name'] == 'Pizarra-WS-Bench'), None)
if not target:
    st, target = req('POST', '/api/boards', {'name': 'Pizarra-WS-Bench'}, token=token)
    assert st in (200, 201), f'Create board failed: {st}'
print(f"SEED_OK board_id={target['id']} token={token}")
"@

$seedOut = docker run --rm --network $NetName python:3.12-slim python -c $seedPy
$seedLine = ($seedOut | Where-Object { $_ -like "SEED_OK *" } | Select-Object -Last 1)
if (-not $seedLine) { throw "Error en la siembra: $seedOut" }
$boardId = (($seedLine -split "board_id=")[1] -split " ")[0].Trim()
$token = ($seedLine -split "token=")[1].Trim()
$wsUrl = "wss://gateway/ws/boards/${boardId}?token=${token}"
Write-Host "  Tablero listo: $boardId" -ForegroundColor Green

Write-Host "[3/3] Ejecutando barrido de concurrencia WebSocket..." -ForegroundColor Yellow
foreach ($vus in $Levels) {
    $statsFile = Join-Path $OutDir "stats-${vus}.csv"
    "ts,name,cpu_pct,mem_usage" | Out-File -FilePath $statsFile -Encoding ascii

    $jobStats = Start-Job -ScriptBlock {
        param($File, $Proj)
        while ($true) {
            $ts = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
            $lines = docker stats --no-stream --format "{{.Name}},{{.CPUPerc}},{{.MemUsage}}" `
                "${Proj}-gateway-1" "${Proj}-pizarra-api-1" "${Proj}-collaboration-api-1" 2>$null
            foreach ($l in $lines) {
                if ($l) { "$ts,$l" | Out-File -FilePath $File -Append -Encoding ascii }
            }
            Start-Sleep -Seconds 2
        }
    } -ArgumentList $statsFile, $Project

    Write-Host ("  -> Nivel {0,4} VUs ({1}s)..." -f $vus, $DurationS) -ForegroundColor White
    try {
        docker run --rm --cpus="6.0" --network $NetName `
            -v "${PSScriptRoot}:/k6:ro" `
            -v "${OutDir}:/resultados" `
            -e VUS=$vus -e DURATION_S=$DurationS -e WS_URL=$wsUrl `
            grafana/k6:0.54.0 run --quiet --summary-export="/resultados/k6-ws-${vus}.json" /k6/k6_pizarra_ws.js | Out-Null
    } finally {
        Stop-Job $jobStats -ErrorAction SilentlyContinue
        Remove-Job $jobStats -ErrorAction SilentlyContinue
    }

    $j = Get-Content (Join-Path $OutDir "k6-ws-${vus}.json") -Raw | ConvertFrom-Json
    $avg = if ($j.metrics.ws_rtt_ms) { $j.metrics.ws_rtt_ms.avg } else { 0 }
    $p95 = if ($j.metrics.ws_rtt_ms) { $j.metrics.ws_rtt_ms.'p(95)' } else { 0 }
    $msgs = if ($j.metrics.ws_messages_received) { $j.metrics.ws_messages_received.rate } else { 0 }
    $err = if ($j.metrics.ws_errors) { $j.metrics.ws_errors.value * 100 } else { 0 }
    Write-Host ("     OK: msg/s={0:N1} | RTT avg={1:N1} ms | p95={2:N1} ms | err={3:N2}%" -f $msgs, $avg, $p95, $err) -ForegroundColor Green

    if ($StopOnErrorPct -gt 0 -and $err -ge $StopOnErrorPct) {
        Write-Host ("  >>> Punto de quiebre WS en {0} VUs (err={1:N2}% >= {2}%). Deteniendo escalada." -f $vus, $err, $StopOnErrorPct) -ForegroundColor Yellow
        break
    }

    if ($vus -ne $Levels[-1]) {
        Start-Sleep -Seconds $CooldownS
    }
}

Write-Host "`nGenerando grafica de rodilla WS y tablas..." -ForegroundColor Cyan
$env:MPLCONFIGDIR = "$env:TEMP\mpl"
python "$PSScriptRoot\generar_pizarra_ws.py"
