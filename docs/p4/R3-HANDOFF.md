# R3 · Handoff para continuar (tras Prompt 21.1)

Documento autocontenido para que Codex, Claude u otro agente continúen sin reconstruir el contexto. Detalle y cifras: [R3-INTEGRATED-DEPLOYMENT-REPORT.md](R3-INTEGRATED-DEPLOYMENT-REPORT.md).

## Estado al cierre (2026-12-12 ≈ 21:10 UTC)

- `p4r3cluster` **en ejecución**, configuración integrada normal (sin overlay benchmark, sin afinidad de CPU), `rs0` PSS sano y aceptación PASS.
- `p4r3control` **detenido** (`compose stop`). Contenedores y volúmenes de A (`p4r3control_mongo_r3_control_data`) y A0 (`p4r3control_a0_mongo`) conservados. Las imágenes `p4r3control-*` corresponden al último fixture construido (**A0**, código original c1557b8); al volver a A hay que reconstruir (`up --build`).
- Ningún tmux activo una vez terminado `p21rust`. No hay campañas en curso.
- Imagen del observador: `collaboard-r3-observer:19`. Imagen de pruebas Rust: `collaboard-r3-p21-pixels-tests`.

## Acceso y convenciones

- Usar SSH de Windows (PowerShell): `ssh arqsoft-cloud`. El `ssh` de Git Bash no tiene la clave.
- PowerShell 5.1 elimina comillas internas y expande `$HOME`/`$?` al llamar a `ssh`. Escribir un script local y enviarlo por stdin: `(Get-Content -Raw f).Replace("`r","") | ssh arqsoft-cloud "bash -s"`. Para tmux, lanzar siempre un archivo wrapper (`tmux new-session -d -s X "bash wrapper.sh"`).
- Al copiar archivos al host: `scp` a `*.new`, `sed -i 's/\r$//'`, `chmod 644` y `mv` atómico. Mantener legibles (`go+rX`) los archivos del repo remoto: las imágenes copian el modo.
- Raíz de estado: `S=~/.local/state/collaboard-r3/p21-P8TZJ5hK`. Contiene `lab.env`, `loopback.yml`, `ca.crt`, `deploy.sh`, `prompt21_validate.sh`, `acceptance.py`, `stages/*.ok` (checkpoints), `public/*.log`, `public/checkpoints.tsv`, `security/` y `pilots/` (envs A/A0, observer envs, CA por fixture, fixtures de Chat y `results/`). **No publicar** dotenv, tokens ni CA.

## Arrays Compose usados

```bash
S=~/.local/state/collaboard-r3/p21-P8TZJ5hK; cd ~/CollaBoard
integrated=(docker compose -p p4r3cluster --env-file $S/lab.env -f docker-compose.yml \
  -f notifications-module/compose.gateway.yml -f docker-compose.r3.yml -f $S/loopback.yml --profile pixels-ui)
bench=("${integrated[@]}" -f docker-compose.r3-benchmark.yml)
# A:  -p p4r3control --env-file $S/pilots/control.env ... -f docker-compose.r3-control.yml -f $S/loopback.yml \
#     -f $S/pilots/volumes-a.yml -f docker-compose.r3-benchmark.yml
# A0: export inmutable en $S/pilots/a0-src (git archive c1557b8) + rendimiento/r3/compose.a0.yml \
#     + $S/pilots/volumes-a0.yml + docker-compose.r3-benchmark.yml, --env-file $S/pilots/a0.env
```

Las definiciones exactas están en `rendimiento/r3/prompt21_pilots.sh`.

## Scripts y re-ejecución

| Acción | Comando (en el host) | Checkpoints |
|---|---|---|
| Despliegue integrado | `bash $S/deploy.sh $S` | `stages/{prepare,build,start,health}.ok` |
| Aceptación + S1–S5 + Rust | `bash $S/prompt21_validate.sh $S` | `stages/{acceptance,security-deps,S1,S2,S3,S3-Mongo,S4,S5-policy,S5-live,S4-web,rust}.ok` |
| Pilotos A0–D + restauración | `bash ~/CollaBoard/rendimiento/r3/prompt21_pilots.sh $S` | `stages/pilot-*.ok` (infra) y `stages/pilot-run-*.done` (corridas) |

Para repetir una etapa, borrar su checkpoint. `prompt21_validate.sh` hace `build --target builder` con un timeout de 240 s: en frío hay que pre-construir antes `docker build --target builder -t collaboard-r3-p21-pixels-tests -f pixels-module/pixel-backend/Dockerfile.r3 pixels-module`.

## Cambios sin commit de Prompt 21.1 (árbol de trabajo, Windows = Azure)

| Archivo | Cambio |
|---|---|
| `rendimiento/r3/run.py` | `--preliminary-no-credit` (rep 1, sin admisión, clasificación PRELIMINARY, sin `azure-block.json`) |
| `rendimiento/r3/prompt21_pilots.sh` | nuevo pipeline de pilotos |
| `security-tests/r3_regression.sh` | `--allowed-ports` del laboratorio para S2/F06 |
| `security-tests/r3_mongo_cluster.py` | sonda `R3_MONGO_IMAGE` (por defecto `mongo:7.0.43`) |
| `pixels-module/pixel-backend/Dockerfile.r3` | builder: `openssl-dev openssl-libs-static pkgconf` + `cargo fetch --locked` (pruebas offline) |
| `docs/p4/R3-INTEGRATED-DEPLOYMENT-REPORT.md`, `docs/p4/R3-HANDOFF.md`, `docs/p4/evidencia/R3/prompt21-*` | documentación y evidencia |

Nota de commit: `.gitignore:31` ignora `*.log`. Los logs de `prompt21-security/` y `prompt21-deployment-logs/` requieren `git add -f` si se quieren versionar. JSON/JSONL/TSV/TXT/TGZ no se ignoran. `prompt21-pilots/raw-k6-console-logs.tgz` pesa ≈ 10 MB.

Los hashes SHA-256 de estos archivos coinciden entre Windows y Azure (verificados al sincronizar). No se hizo commit, push, merge, reset ni clean. `prompt21_{deploy,validate,acceptance}.sh/.py` de Codex existen en `rendimiento/r3/` de Windows y como copia en `$S` (idénticos por hash), pero no en el repo remoto.

**Imagen `p4r3cluster-pixels-api` en ejecución**: se construyó antes del cambio de `Dockerfile.r3`. El cambio solo afecta a la etapa builder y no al código. Si se reconstruye, recompila (≈ 5–7 min).

## Pendiente para Prompt 22 (campaña)

1. **Azure Monitor autenticado**: capturar créditos/CPU/disco/red con `azure_credits.py collect|admit|classify` desde Windows (`az login`). Sin admisión válida, `run.py` no ejecuta Pixels/Chat en el host salvo `--preliminary-no-credit`, que nunca produce corridas VERIFIED.
2. Lanzar `sample_azure_guest.sh` en paralelo a cada bloque.
3. Investigar el consumo de CPU de los nodos MongoDB de 48–80 % de un núcleo con 1 VU, también en A0 sin streams, antes de fijar niveles y aplicar leyes operacionales.
4. Repetir el piloto de interferencia del stream (B con y sin `--without-stream`) con tres repeticiones comparables (criterio ≤ 5 % en P95 y CPU mediana).
5. Definir `R3_LEVELS` y ejecutar la matriz A0/A/B/C/D × {pixels, chat} × 3 repeticiones según `R3-EXPERIMENT-RUNBOOK.md`, con admisión por bloque.
6. Serie de replication lag bajo carga (no capturada en los pilotos).
