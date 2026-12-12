param(
  [ValidateSet('demo','prepare','status','failover-lab','s4')][string]$Action='demo',
  [switch]$Auto
)
$ErrorActionPreference='Stop'
Set-Location (Resolve-Path (Join-Path $PSScriptRoot '..'))
switch ($Action) {
  'demo' {
    if ($Auto) { python r1/demo_R1.py --auto } else { python r1/demo_R1.py }
  }
  'prepare' {
    python reliability-tests/r1_replication_failover.py prepare-primary
    if ($LASTEXITCODE -ne 0) { exit 1 }
    python reliability-tests/r1_replication_failover.py start-standby
    if ($LASTEXITCODE -ne 0) { exit 1 }
    python reliability-tests/r1_replication_failover.py enable-sync
  }
  'status' { python reliability-tests/r1_replication_failover.py status }
  'failover-lab' {
    if ($env:R1_LAB_CONFIRMO -ne 'SI') { throw 'Solo entorno descartable. Definir R1_LAB_CONFIRMO=SI' }
    python reliability-tests/r1_replication_failover.py failover --lab-only --api
  }
  's4' { python reliability-tests/r1_replication_failover.py s4 }
}
exit $LASTEXITCODE
