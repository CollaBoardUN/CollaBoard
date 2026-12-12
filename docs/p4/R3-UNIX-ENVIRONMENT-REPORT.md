# R3 · Entorno Unix y transferencia controlada

Responsable: Marlon David Pabón Muñoz, CollaBoard P4. La VM Arqsoft ejecuta Ubuntu Server 24.04.5 LTS amd64. Host mapabon, usuario ph4ntom. Windows conserva el repositorio principal en C:\Users\marlo\CollaBoard. El repositorio experimental está en /home/ph4ntom/CollaBoard. Ambos mantienen feat/p4-Marlon-tarea y HEAD c1557b80b43a3092bb347a975adeed18074e8212.

## Conexión y herramientas

SSH por alias arqsoft pasó con BatchMode y verificación estricta de host. La ejecución inicial en el sandbox no veía la configuración o el agente SSH de Windows. La ejecución autorizada sí los usó. La VM resolvió download.docker.com y recibió HTTP/2 200. NTP y la sincronización estaban activos. Se consultaron el estado de dpkg y las actualizaciones pendientes.

| Recurso o herramienta | Observado |
|---|---|
| CPU | 4 vCPU |
| RAM | 4,7 GiB utilizables y 4,3 GiB disponibles en reposo |
| Swap | 4,0 GiB, 0 B en uso |
| Disco | ext4, 66 GiB libres tras la preparación |
| Git, Python, PyYAML | 2.43.0, 3.12.3 y 6.0.1 |
| Node y k6 | Node 22.24.0 y k6 0.54.0 en ~/.local/bin. Artefactos verificados por suma SHA-256. |
| Compose | Binario autónomo 2.32.4 verificado por suma SHA-256. Usado solo para comprobar modelos sin daemon. |
| Docker Engine, Buildx, Compose plugin, python3-venv | Pendientes de la instalación administrativa. |

[Versiones](evidencia/R3/prompt20-versiones.txt) · [Verificaciones](evidencia/R3/prompt20-verificaciones.txt)

## Transferencia e integridad

[transfer_unix.py](../../rendimiento/r3/transfer_unix.py) prepara un pack de objetos Git de la ascendencia de la rama, un parche binario y un ZIP con los archivos nuevos seleccionados. La revisión por rutas y firmas bloquea material privado conocido. La lista positiva excluye dotenv con secretos, claves, cachés, resultados históricos ajenos a R3 y builds. Los dotenv de ejemplo rastreados se conservan como plantillas. El pack omitió dos blobs de un .pyc histórico que ya no existe en HEAD. Los commits conservan sus SHA y las únicas ausencias históricas corresponden a esos dos blobs regenerables. La copia usa el mecanismo de historial parcial de Git y carece de remoto de publicación.

Antes de instalar la copia se comprobaron el manifiesto SHA-256, los artefactos, el parche reproducido byte a byte y las sumas de los 65 archivos nuevos. La validación incluyó ocho modificaciones rastreadas, conectividad Git, finales LF del material operativo, modos POSIX, sintaxis Bash e índice sin cambios. Las evidencias previas mantienen sus bytes. La publicación del directorio usó una operación sin sobrescritura.

Para reproducir el empaquetado y la restauración desde PowerShell, ejecutar desde el repositorio original y apuntar a una VM con el destino todavía libre.

```powershell
$pkg = Join-Path $env:TEMP ("collaboard-r3-" + [guid]::NewGuid().ToString("N"))
python -B rendimiento/r3/transfer_unix.py pack --repo . --package $pkg
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$manifest = (Get-FileHash (Join-Path $pkg "manifest.json") -Algorithm SHA256).Hash.ToLower()
$stage = ssh -o BatchMode=yes -o StrictHostKeyChecking=yes arqsoft 'umask 077; mktemp -d /home/ph4ntom/.collaboard-r3.XXXXXXXX'
if ($LASTEXITCODE -or $stage -notmatch '^/home/ph4ntom/\.collaboard-r3\.[a-zA-Z0-9]+$') { exit 2 }
$files = @('history.pack','r3.patch','r3-untracked.zip','transfer_unix.py','manifest.json') |
  ForEach-Object { Join-Path $pkg $_ }
scp -o BatchMode=yes -o StrictHostKeyChecking=yes @files "arqsoft:$stage/"
if ($LASTEXITCODE) { exit $LASTEXITCODE }
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes arqsoft "python3 -B $stage/transfer_unix.py restore --package $stage --manifest-sha256 $manifest"
```

[Manifiesto](evidencia/R3/prompt20-manifiesto-transferencia.json) · [Resultado de restauración](evidencia/R3/prompt20-verificacion-transferencia.json)

## Modelos y capacidad

En Ubuntu pasaron PSS, control A y A0 desde los Compose del commit base, así como sus variantes con benchmark. El modelo experimental conserva exactamente dos bindings loopback. Pasaron diez unitarias del banco. Las comprobaciones usaron las variables de ejemplo y Compose autónomo sin daemon. El plugin instalado por APT debe pasar [check_unix.sh](../../rendimiento/r3/check_unix.sh) tras la instalación.

Las cifras de memoria son un presupuesto inicial para coexistencia durante el piloto. Los límites declarados se identifican en la tabla. Los demás valores son estimaciones que deben contrastarse con docker stats, free, vmstat y presión de memoria.

| Componente | Presupuesto |
|---|---:|
| MongoDB PSS | 3,00 GiB en límites, 1 GiB y hasta 1 vCPU por nodo. Caché WiredTiger de 0,5 GiB por nodo dentro del límite. |
| Cuatro PostgreSQL | 0,80 GiB en conjunto. |
| Chat Java | 0,65 GiB. |
| Pixels | 0,25 GiB. |
| Gateway y reverse proxy | 0,20 GiB en conjunto. |
| Auth, Pizarra, Colaboración, RabbitMQ, Notification API, Message Worker y UI | 1,50 GiB en conjunto. |
| k6 | 0,50 GiB iniciales, sujeto a VUs y conexiones. |
| Observador | Límite de 192 MiB y cuota de 0,50 CPU sobre una vCPU reservada. |
| Ubuntu, Docker y margen de sistema | 0,75 GiB. |

La suma es **7,84 GiB**. **8 GiB utilizables** son el mínimo provisional del piloto completo. Para builds y carga, 10–12 GiB aportan margen, sujeto a medición. Con cuatro vCPU y una reservada para cada herramienta, el SUT queda en dos vCPU. Para reducir contención de CPU durante la medición de PSS, planificar seis vCPU, cuatro para SUT, una para k6 y una para el observador. La swap queda fuera del presupuesto experimental. Los límites del stack se conservaron.

## Intervención administrativa

Revisar [setup_unix.sh](../../rendimiento/r3/setup_unix.sh) y ejecutar personalmente desde Windows.

```powershell
ssh -t arqsoft 'set -o pipefail; umask 077; cd "$HOME/CollaBoard" && sudo bash rendimiento/r3/setup_unix.sh --admin 2>&1 | tee -a "$HOME/.local/state/collaboard-r3/prompt20-admin.log"'
```

El script instala paquetes del repositorio oficial de Docker para Noble con una clave dedicada, habilita el daemon y prueba hello-world. Si encuentra configuración APT distinta o paquetes en conflicto, deja esos archivos y paquetes intactos para revisión. Las opciones de usuario ya se ejecutaron. [Instalación oficial](https://docs.docker.com/engine/install/ubuntu/)

Autorizar por separado la incorporación de ph4ntom al grupo docker. El grupo permite controlar el daemon y concede privilegios equivalentes a root en la VM. Abrir una conexión nueva para incorporar el grupo a la sesión. [Permisos del grupo Docker](https://docs.docker.com/engine/install/linux-postinstall/#manage-docker-as-a-non-root-user)

```powershell
ssh -t arqsoft 'sudo usermod -aG docker ph4ntom'
ssh -o BatchMode=yes arqsoft 'set -o pipefail; umask 077; cd "$HOME/CollaBoard" && bash rendimiento/r3/check_unix.sh 2>&1 | tee -a "$HOME/.local/state/collaboard-r3/prompt20-plugin.log"'
```

El despliegue integrado, la regresión S1–S5, los pilotos y la matriz quedan NOT RUN. Tras la instalación y el ajuste de recursos, seguir el [despliegue](R3-UBUNTU-DEPLOYMENT.md) y el [runbook](R3-EXPERIMENT-RUNBOOK.md).

| Criterio | Estado |
|---|---|
| SSH AUTOMÁTICO | PASS |
| UBUNTU | NOT READY para despliegue integrado |
| DOCKER ENGINE | FAIL · instalación y hello-world pendientes |
| DOCKER COMPOSE | PASS en modo autónomo · plugin APT pendiente |
| REPOSITORIO TRANSFERIDO | PASS |
| INTEGRIDAD R3 | PASS |
| MODELOS COMPOSE | PASS |
| CAPACIDAD DE RECURSOS | LIMITED |
| GIT WINDOWS PRESERVADO | PASS |
| LISTO PARA PROMPT 21 | NO |
