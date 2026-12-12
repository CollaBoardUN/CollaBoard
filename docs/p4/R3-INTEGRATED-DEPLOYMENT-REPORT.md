# R3 · Informe de despliegue integrado en Azure (Prompt 21 / 21.1)

| Campo | Valor |
|---|---|
| Escenario | R3 — Cluster Pattern MongoDB PSS (`rs0`) |
| Host | `arqsoft-cloud` · hostname `collaboard-r3` · Ubuntu 24.04 · Standard_B4as_v2 (4 vCPU, 16 GiB) |
| Repositorio | `/home/ph4ntom/CollaBoard` · rama `feat/p4-Marlon-tarea` · HEAD `c1557b80b43a3092bb347a975adeed18074e8212` + árbol de trabajo R3 sin commit |
| Herramientas | Docker Engine 29.10.2 · Compose 5.8.1 · k6 0.54.0 |
| Proyecto Compose | `p4r3cluster` (B/C/D e integrado) · `p4r3control` (A y A0, secuenciales) |
| Raíz de estado | `~/.local/state/collaboard-r3/p21-P8TZJ5hK` (dotenv, CA, tokens y logs privados; fuera del repo) |
| Ejecución | 2026-12-12, 19:30–21:00 UTC · Codex (Prompt 21) → Claude Code (Prompt 21.1) |

## 1. Bloqueo de arranque: causa raíz

**Síntoma.** `p4r3cluster-rabbitmq-1` en `Restarting (1)` (14 reinicios); `mongo-rs-init` y todos los servicios dependientes en `Created`.

**Evidencia.**

```
[error] File operation error: eacces. Target: /etc/rabbitmq/rabbitmq.conf. Function: get_file.
BOOT FAILED — {error,failed_to_parse_configuration_file}
```

En la imagen construida: `-rw------- root root /etc/rabbitmq/rabbitmq.conf` y `definitions.template.json`. El contenedor no monta configuración (solo el volumen `rabbitmq_data`). El broker baja privilegios al usuario `rabbitmq` y no puede leer archivos `0600` de root.

**Causa raíz: migración Windows → Linux.** La transferencia del árbol de trabajo al host Azure dejó 1259 archivos en `0600` y 244 directorios en `0700` (umask 077). `COPY` en los Dockerfile conserva el modo. No es un defecto de R3 ni del código de RabbitMQ: en Docker Desktop/Windows el contexto de build llega con `0644/0755`.

**Alcance auditado.** Se ejecutó cada imagen con su usuario de runtime y se probó la legibilidad:

| Imagen | Usuario | Hallazgo |
|---|---|---|
| rabbitmq | rabbitmq (tras entrypoint) | `rabbitmq.conf`, `definitions.template.json` ilegibles → **causa del bloqueo** |
| collaboration-api | appuser | `/app/app`, `/app/migrations` no atravesables → habría fallado tras RabbitMQ |
| pizarra-api | appuser | `/app/app`, `/app/scripts`, `/app/migrations` no atravesables → ídem |
| pixels-ui | nginx (worker) | SVG estáticos ilegibles → 403 en `logo`/`favicon` |
| gateway, reverse-proxy | nginx master root | configuración leída por root: sin efecto |
| auth, chat, notification, message-worker, pixels-api, web-ssr | no root | sin archivos ilegibles (artefactos generados en etapa builder) |

`mongo-rs-init` no había fallado. Quedó en `Created` porque `compose up --wait` abortó por RabbitMQ.

## 2. Correcciones aplicadas

| # | Cambio | Ámbito | Tipo |
|---|---|---|---|
| 1 | `chmod go+rX` del árbol remoto (excepto `.git` y la raíz del repo); 0 archivos ilegibles después | Host Azure | Entorno |
| 2 | Reconstrucción **solo** de `rabbitmq`, `collaboration-api`, `pizarra-api`, `pixels-ui`; resto de imágenes y todos los volúmenes reutilizados | Host Azure | Entorno |
| 3 | `deploy.sh` de Codex relanzado: checkpoints `prepare`/`build` omitidos, `start` y `health` OK | Estado | — |
| 4 | `acceptance.py` = copia de `prompt21_acceptance.py` en la raíz de estado (el validador de Codex lo invoca con ese nombre) | Estado | Lab |
| 5 | `security-tests/r3_regression.sh`: pasa `--allowed-ports <http>,<tls>` a S2 derivado de `R3_HTTP_URL`/`R3_BASE_URL` | R3 | Lab |
| 6 | `security-tests/r3_mongo_cluster.py`: sonda con `R3_MONGO_IMAGE` (por defecto `mongo:7.0.43`, la imagen fijada de los nodos) en lugar de `mongo:7`, ausente con `--pull=never` | R3 | Lab |
| 7 | `pixels-module/pixel-backend/Dockerfile.r3` (etapa builder): `cargo fetch --locked` para que las pruebas `--offline` en `net-mongo` (interna) tengan dev-dependencies, y `openssl-dev openssl-libs-static pkgconf` para compilar `reqwest`/`openssl-sys` de las pruebas. Antes: timeout 124 (compilación en frío > 240 s), luego `failed to download core_detect` y luego `openssl-sys` | R3 | Lab |
| 8 | `rendimiento/r3/run.py`: opción `--preliminary-no-credit` (solo `rep 1`, solo en `collaboard-r3`, incompatible con `--azure-admission`); marca `classification: PRELIMINARY_NO_CREDIT_CONTROL` y no genera `azure-block.json`, por lo que nunca puede clasificarse VERIFIED | R3 | Metodología (explícita) |
| 9 | `rendimiento/r3/prompt21_pilots.sh` (nuevo): pipeline autónomo con checkpoints A0/A/B/C/D y restauración | R3 | Nuevo |

No se modificó código de otros integrantes. Pruebas locales de `run.py`: `python -m unittest test_run test_azure_credits` → 15 OK.

**Incidente controlado.** Un lanzamiento de tmux desde PowerShell perdió las comillas y creó un `validation.rc` prematuro. El wrapper inició `pilot-B-up` (`compose up` con overlay) mientras corría la regresión. Se detuvo el proceso (propio) antes de recrear contenedores. Se verificó que gateway y reverse-proxy conservaban creación 19:38:51 y sin etiqueta benchmark. No afectó a la evidencia.

## 3. Stack integrado

Tras la corrección: 19 servicios en ejecución + 2 inicializadores `Exited (0)` (`mongo-keyfile-init`, `mongo-rs-init`), `restart=0`, `oom=false`. HTTPS solo en loopback `127.0.0.1:18088/18443`; `net-mongo` interna; nodos MongoDB sin puertos publicados (verificado por `deploy.sh prepare`).

## 4. MongoDB PSS, Chat y Pixels (aceptación)

`acceptance` (checkpoint `acceptance.ok`):

- `rs0` con 1 PRIMARY + 2 SECONDARY.
- Chat por TLS: titular 201, reintento con mismo `client_message_id` 200 con la misma respuesta, **una sola** escritura leída con `readConcern: majority`.
- Pixels por TLS: 200, cooldown 429 en segunda coordenada, FIFO en la misma coordenada y color final confirmado por mayoría.

Se repitió al final de la restauración (`pilot-restore-integrated.ok`): PASS.

## 5. Seguridad S1–S5

| Prueba | Resultado | Nota |
|---|---|---|
| S1 TLS | PASS | |
| S2 Reverse proxy (K01–K05, F01–F06) | PASS (2.ª corrida) | 1.ª corrida: F06 FAIL solo por puertos del laboratorio 18088/18443 no declarados; corregido (#5). F06 sigue exigiendo que ningún otro puerto del stack responda en loopback ni en IP LAN |
| S3 Segmentación | PASS | |
| S3-Mongo (R3) | PASS (2.ª corrida) | 1.ª: `docker run` 125 por imagen `mongo:7` ausente; corregido (#6). Los 3 nodos: red interna, sin puertos, keyfile `999:999:0400` |
| S4 Sesión | PASS | |
| S4-web refresh (JWT 5 s, auth-api restaurado) | PASS | |
| S5-policy (RBAC) | PASS | |
| S5-live (PDP Chat: titular sí, externo no) | PASS | |
| Pruebas Rust Pixels (unitarias + `rs0_replay_and_stale_write` + `single_flush_confirms`) | PASS (4.ª corrida) | 12 unitarias OK (2 ignoradas que se ejecutan aparte), `rs0_replay_and_stale_write` OK y `single_flush_confirms_one_hundred_individual_records_in_fifo_order` OK contra `rs0` real. Fallos previos de entorno corregidos (#7) |

## 6. Pilotos A0, A, B, C, D

**Clasificación: PRELIMINARES.** Sin admisión Azure Monitor (créditos CPU no controlados). 1 VU, rep 1, 15 s de warm-up + 60 s de medición + gracia, drenaje 45 s. Afinidad: SUT `0-1`, generador k6 `2`, observador `3` (generador compartido en la VM). Overlay `docker-compose.r3-benchmark.yml` verificado con `verify_model.py` en cada fixture. Las sondas gateway no requieren admisión. Las 21 corridas terminaron `COMPLETE`, con `k6_exit=0`, `restart_detected=[]`, cero 429 de gateway y cero 429 sin origen.

### Aplicación y persistencia

| Run | Cond. | Carga | Intentos (HTTP) | avg / P50 / P95 / P99 ms | Admitidas/s | Durable en ventana/s | Durables finales | Duplicados |
|---|---|---|---|---|---|---|---|---|
| a0-pi-…3221f278 | A0 | Pixels | 12 (200) | 1.75 / 1.67 / 2.50 / 2.51 | 0.20 | n/d (standalone) | 12 | 0 |
| a0-ch-…4d4ec734 | A0 | Chat | 59 (201) | 27.58 / 24.58 / 46.24 / 64.06 | 0.98 | n/d (standalone) | 59 | 0 |
| a-pi-…14abe2c5 | A | Pixels | 12 (200) | 1.82 / 1.63 / 2.86 / 3.32 | 0.20 | 0.20 | 12 | 0 |
| a-ch-…c8c2b085 | A | Chat | 59 (201) | 26.32 / 24.53 / 39.23 / 51.15 | 0.98 | 0.98 | 59 | 0 |
| b-pi-…0ed0656e | B | Pixels | 12 (200) | 2.36 / 1.62 / 5.79 / 7.48 | 0.20 | 0.20 | 12 | 0 |
| b-pi-…fe36a166 | B sin stream | Pixels | 12 (200) | 1.73 / 1.73 / 2.28 / 2.62 | 0.20 | n/d (sin stream) | 12 | 0 |
| b-ch-…abcde176 | B | Chat | 58 (201) | 37.57 / 34.52 / 58.05 / 75.69 | 0.97 | 0.97 | 58 | 0 |
| c-pi-…fac01e70 | C | Pixels | 12 (200) | 1.79 / 1.73 / 2.39 / 2.46 | 0.20 | 0.20 | 12 | 0 |
| c-ch-…90c68bc5 | C | Chat | 59 (201) | 30.06 / 26.47 / 52.25 / 60.30 | 0.98 | 0.98 | 59 | 0 |
| d-pi-…5a90982f | D | Pixels | 12 (200) | 1.95 / 1.70 / 3.34 / 3.71 | 0.20 | 0.20 | 12 | 0 |
| d-ch-…90b6341a | D | Chat | 56 (201) | 75.33 / 25.64 / 65.30 / 1161.17 | 0.93 | 0.93 | 56 | 0 |
| d-pi-…df6e6026 | D | Pixels | 12 (200) | 1.81 / 1.54 / 3.09 / 3.15 | 0.20 | 0.20 | 12 | 0 |

Todas las corridas: `accepted = confirmed`, `failed = unknown = pending = 0`, colas drenadas (Pixels).

### Falla del PRIMARY (D) y degradación (C)

| Run | Elección T0→T1 (ms) | RTO escritura por mayoría (ms, válido) | Reintegración T4 (ms) | RPO: confirmadas pre-fallo / ausentes o alteradas |
|---|---|---|---|---|
| d-pi-…5a90982f | 2323 | 3086 (sí) | 40634 | 5 / 0 |
| d-ch-…90b6341a | 2480 | 2490 (sí) | 41649 | 21 / 0 |
| d-pi-…df6e6026 | 2609 | 3842 (sí) | 40775 | 5 / 0 |

T0 = SIGKILL del PRIMARY (die/137 correlacionado al reloj monotónico), T1 = primer `hello` del nuevo PRIMARY (resolución de sondeo ≤ 76 ms), T4 = nodo reintegrado con lag de optime 0 s (incluye el reinicio por el runner). **RPO observado = 0.** La cola P99 de 1161 ms en D-Chat corresponde a la ventana de elección. C (un SECONDARY detenido) no degradó latencia ni durabilidad con 1 VU.

### Restauración tras fallos

Después de cada piloto C/D: `rs0` = 1 PRIMARY + 2 SECONDARY y todos los contenedores `restart=0`, `oom=false`. Tras D el PRIMARY cambia de nodo (p. ej. `mongo-node-3`), lo cual es correcto. Al terminar A0, `p4r3control` quedó detenido (`compose stop`, volúmenes conservados). `p4r3cluster` se recreó sin overlay benchmark (límites normales de gateway/proxy), sin afinidad (`cpuset 0-3`), con PSS sano y aceptación PASS.

### Gateway (sondas sin escrituras)

| Cond. | tls (req · P95 ms) | hop 404 (req · P95 ms) | route `/api/pixels/stats` (req · P95 ms) |
|---|---|---|---|
| A0 | 176 741 · 0.36 | 40 189 · 3.18 | 60 · 2.94 |
| A | 176 683 · 0.38 | 48 142 · 3.05 | 60 · 2.95 |
| B | 163 738 · 0.50 | 41 777 · 3.81 | 60 · 3.54 |

En `hop`, el reverse proxy llega a 84–91 % de CPU (1 VU en bucle cerrado). Es un límite propio del borde, que se debe atribuir fuera de la aplicación.

### Recursos efectivos (picos de `docker stats` por corrida)

- Nodos MongoDB con `cpus=1.0`, `mem_limit=1 GiB` y WiredTiger cache 0.5 GB en A0–D. Picos de 48–80 % de un núcleo por nodo **incluso con 1 VU y en A0 (sin change streams)**. Hay que investigar antes de la campaña si es costo de fondo (FTDC, checkpoints, sondeo del observador o heartbeats) o un artefacto de muestreo instantáneo. Afecta a la estimación de utilización y a las leyes operacionales.
- APIs: chat-api ≤ 9 %, pixels-api ≤ 5 %, gateway ≤ 22 %.
- RAM pico por contenedor: 229–327 MiB. Host: 4 vCPU, 15 GiB, ≈ 2.4 GiB usados con el stack integrado; disco `/` 23 GiB/123 GiB.

## 7. Metodología preservada y alcance

- Laboratorio 6 / artifact P3: 60 s efectivos por nivel, warm-up separado, throughput exitoso **y** durable, avg/P50/P95/P99, CPU/RAM/disco (`docker stats`), RTO/RPO con hitos T0–T4. Cada `result.json` y `resources.jsonl` conserva los datos.
- TLS y autenticación en todas las corridas (origen HTTPS loopback con CA del fixture, token sintético de Chat). Agrupación WebSocket de 50 ms sin cambios (no se tocó código de aplicación).
- **No evaluado con pilotos de 1 VU**: óptimo, rodilla, límite práctico y leyes operacionales (Little, utilización). Tampoco el criterio de interferencia del stream (≤ 5 % en P95 y CPU sobre 3 repeticiones): el piloto B con y sin stream (P95 5.79 frente a 2.28 ms con 12 muestras) no es concluyente. Todo esto queda para la campaña.
- **Campaña definitiva no ejecutada** (tres repeticiones por nivel), conforme al alcance del prompt.

## 8. Telemetría pendiente

- **Azure Monitor autenticado** (créditos CPU `Remaining/Consumed`, `Percentage CPU`, disco y red de la VM). Sin esa captura, `run.py` exige admisión para Pixels/Chat. Por eso todos los pilotos de aplicación son `PRELIMINARY_NO_CREDIT_CONTROL`.
- `sample_azure_guest.sh` (muestreo del huésped) no se ejecutó durante los pilotos.
- Replication lag continuo bajo carga: solo se observó el lag de optime en la reintegración (T4); no hubo series de lag durante B/C.

## 9. Evidencia

- `docs/p4/evidencia/R3/prompt21-deployment.txt`: cronología, checkpoints y comandos.
- `docs/p4/evidencia/R3/prompt21-security/`: logs S1–S5, S3-Mongo, S4-web y Rust.
- `docs/p4/evidencia/R3/prompt21-pilots/`: `result.json`, `resources.jsonl`, `majority.jsonl`, logs k6 y de restauración de las 21 corridas.

La evidencia se copió sin dotenv, tokens, CA ni claves. Se aplicó redacción automática de cualquier valor secreto de los dotenv del laboratorio.
