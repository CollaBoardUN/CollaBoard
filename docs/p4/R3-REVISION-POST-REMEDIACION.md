# R3 · Revisión independiente posterior a la remediación

CollaBoard P4 · Arquitectura de Software 2026-II · Equipo 1e · Universidad Nacional de Colombia.
Responsable del escenario R3: Marlon David Pabón Muñoz.
Repositorio `C:\Users\marlo\CollaBoard`, rama `feat/p4-Marlon-tarea`, HEAD `c1557b80b43a3092bb347a975adeed18074e8212` (los cambios de R3 siguen en el árbol de trabajo, sin commit).

Revisión preparada con asistencia de IA (Claude) a solicitud del responsable. Valida las correcciones del Prompt 06.1 y la ejecución autónoma frente a la [revisión independiente](R3-REVISION-INDEPENDIENTE.md). No repite la auditoría inicial.

## 0. Alcance y método

- **Qué se hizo.** Lectura estática del código actual y comparación con `git diff c1557b8`. Se contrastó cada cifra de [R3-REMEDIACION.md](R3-REMEDIACION.md) y [R3-AUTONOMOUS-EXECUTION-REPORT.md](R3-AUTONOMOUS-EXECUTION-REPORT.md) con las salidas originales de `docs/p4/evidencia/R3/` y con los scripts que las produjeron.
- **Código revisado:**
  - `mongo/r3/prompt06_failover.py` y `prompt06-chat-failover.py`.
  - `rendimiento/r3/*`, `docker-compose.r3-control.yml` y `security-tests/s3_segmentacion.py`.
  - La configuración del gateway.
- **Qué no se hizo.** No se compiló, no se ejecutaron pruebas, no se usó Docker y no se detuvo ningún contenedor. No se modificó código. El único archivo creado es este documento.
- **Cómo leer cada PASS.** Un PASS de este documento significa que:
  - el código hace lo que se afirma;
  - existe una salida original coherente con el código y con el script que la generó.

  No es una reejecución independiente.

## 1. Resumen ejecutivo

- **P1-01 está corregido en el código y en la evidencia.**
  - El presupuesto de 20 s empieza en el primer intento (`worker.rs:358-371`).
  - La espera en cola ya no puede terminar un evento admitido (`db.rs:280-281`, `worker.rs:137-149`).
  - La admisión se cierra con HTTP 503 antes de pintar cuando:
    - la operación pendiente más antigua cumple 16 s (`db.rs:301-312`);
    - se agota la capacidad de 10 000 eventos o 16 MiB (`db.rs:313-338`).
  - El smoke real muestra un evento con 21 094 ms de espera y cero intentos, un 503 por antigüedad, y después `first_attempts=1 confirmed=1 failed=0` con `flush_ms=22151`.
- **Persistencia de Pixels.** Escritura por mayoría con journal, guarda de época y secuencia, conciliación exacta por mayoría y FIFO de 100 registros: correctos en el código y probados contra MongoDB 7.0.43 real. La cohorte de failover conserva secuencias 2–101 contiguas, un solo color y cero duplicados.
- **Failover.** Hay dos SIGKILL reales aislados, sin carga. Pixels se recuperó en 7,025 s y Chat en 5,870 s, cada uno con una sola muestra. El T1 de Chat no es válido: se observó 19,5 s *después* de T2, por un defecto del observador. No se ejecutaron la pérdida de quórum (T8) ni el failover bajo carga (D).
- **RPO.** Está verificado solo sobre universos mínimos:
  - escrituras confirmadas antes de T0: una en Pixels y una en Chat;
  - escrituras posteriores a T0: 99 + 1 eventos de Pixels y un mensaje de Chat.

  No hay pérdida ni duplicados observados. Esto sigue sin ser un RPO de carga.
- **S3.** El modo `--topologia r3` es correcto y estricto en el código. La matriz TCP y S1–S5 integradas están NOT RUN.
- **El banco k6 no está listo para la matriz definitiva.** Encontré cuatro defectos nuevos que invalidarían o sesgarían las mediciones (§4, N-01 a N-04):
  - **N-01, el más grave:** el gateway limita a 30 r/s y 60 conexiones por IP. Todo k6 sale de loopback, así que la rodilla observada sería la del rate limiter, a unos 30–75 VUs, y no la de R3.
- **Decisión.** Las correcciones C1–C6 bastan para **iniciar el piloto integrado en Ubuntu**. No bastan para la experimentación definitiva.

## 2. Verificación de los quince puntos solicitados

| # | Punto | Lo que dice el código | Lo que dice la evidencia original | Estado |
|---|---|---|---|---|
| 1 | P1 con 21 094 ms en cola | `begin_attempt` fija `first_attempt_at` solo cuando `attempts == 0`, y el plazo se calcula desde ahí (`worker.rs:358-371`). `flush_head` solo termina un evento por plazo si ya tiene `first_attempt_at` (`worker.rs:137-149`). Sin época, se llama a `refresh` sin consumir intentos (`worker.rs:157-160`). | `prompt06-1-failover.txt`: "cola >20 s: 21094 ms, primer intento pendiente, 503 sin pintar". Primer resumen: `accepted=1 confirmed=1 failed=0 first_attempts=1 rejected_age=1 flush_ms=22151`. `transient=8` con `retries=0` es coherente, porque los fallos de `prepare` cuentan como transitorios y no como reintentos. | **PASS.** Matiz: el smoke real cubre la espera sin época (arranque sin MongoDB). La espera detrás de una cabeza lenta con época ya establecida la cubren `queue_wait_over_twenty_seconds_does_not_consume_write_budget` y `aged_head_is_really_attempted_and_retained_on_connection_loss` (`worker.rs:442-473`). |
| 2 | 503 antes de modificar el canvas | `apply_pixel` llama a `reserve` antes del cooldown, del canvas, de las métricas y del buffer WS (`state.rs:97-106`). La reserva fallida devuelve `PersistenceUnavailable`, que se mapea a 503 con `type: "ERROR"` (`routes.rs:148`). El cooldown sigue en 429. | Unitarias `full_or_closed_admission_does_not_change_canvas_cooldown_or_ws` y `aged_backlog_returns_503_without_painting_or_dropping_the_head` (`db/tests.rs:54-78`, `303-345`). Smoke: "503 sin pintar". | **PASS.** Cambio observable documentado (`R3-DISENO.md:130`). |
| 3 | Persistencia majority | Cliente con `w:majority`, `j:true`, `wtimeout` de 2 s y lectura majority (`db.rs:181-195`). CONFIRMED solo tras `modified/upserted` o tras una lectura majority de la versión exacta (`db.rs:510-535`). | `prompt06-1-fifo100.txt`, `prompt06-1-replay.txt`, `r3-pixels-reconciliacion.json`. | **PASS.** |
| 4 | FIFO, idempotencia y reconciliación | Secuencia asignada bajo el mismo `MutexGuard` que pinta y publica en WS (`db.rs:148-174`, `state.rs:97-146`). `$replaceWith/$cond` sobre `(r3Epoch, r3Sequence)` (`db.rs:555-574`). Un replay obsoleto da `Obsolete`, se cuenta como UNKNOWN y nunca como CONFIRMED (`worker.rs:190-200`). | Replay real: el rojo de una época anterior no sustituye al azul confirmado y `count == 1` (`db/tests.rs:146-205`). La reconciliación tras T4 da 100/100, época 7, secuencias 2–101, `faltantes: 0` y `duplicados: 0`. | **PASS.** |
| 5 | Procesamiento de 100 registros | `BATCH_SIZE=100` y `FLUSH_INTERVAL=2 s` (`worker.rs:5-6`). Escritura individual secuencial, el mismo mecanismo `update_one` de la base (`c1557b8:db.rs:152-165`). | `single_flush_confirms_one_hundred_individual_records_in_fifo_order`: `confirmed=100, pending=0, flushes=1` y `r3Sequence` igual a la posición (`db/tests.rs:226-301`). 0,59 s en total, incluida `prepare`. | **PASS.** Cota útil: ≤ 5,9 ms por escritura en Docker Desktop sin carga. |
| 6 | SIGKILL de Pixels | `prompt06_failover.py` exige el `die` con exitCode 137, `T0 ≤ T1 ≤ T3`, que la víctima no se haya reiniciado, la cohorte de 100 con cero FAILED/UNKNOWN y el `StartedAt` de la API sin cambios (`:140-163`). | T0 20:20:14.401Z. El log de Pixels registra `server_selection` a las 20:20:17.12, `majority_confirmed` a las 20:20:21.288 y el resumen `confirmed=101 retries=2 failed=0 unknown=0` a las 20:20:21.67. La línea temporal es coherente. | **PASS preliminar** (n=1, sin carga, Docker Desktop). |
| 7 | SIGKILL de Chat | `ChatR3IntegrationTest#recoversConfirmedWritesAfterSandboxPrimaryIsKilled`: HTTP real contra Chat en proceso, PDP simulado, conteo majority antes y después de T4 (`ChatR3IntegrationTest.java:122-166`). | `r3-chat-sigkill.txt`: T2−T0 = 5870 ms con un solo intento, enviado a +942 ms y respondido con 201 tras unos 4,9 s, porque el driver esperó la elección. `2/2 duplicates=0`. | **PASS preliminar.** No pasa por gateway, TLS ni PDP real. |
| 8 | RTO preliminar y timestamps | T0 sale de `docker events` y T1/T3 de `mongosh Date.now()`, todo en el mismo host Docker. | Pixels: T1 +6924 ms, T3 +7025 ms, T4 +25 653 ms. Chat: T2 +5870 ms y T1 +25 360 ms, **posterior a T2**. | **OBSERVADO.** T1 de Chat inválido (N-04). T4 depende de cuándo el script reinicia el nodo y no es una propiedad del sistema. |
| 9 | RPO limitado a lo reconciliado | Pixels: `earlier`, confirmado antes de T0, se verificó por mayoría durante la degradación; la cohorte de 100 se verificó tras T4. Chat: `baseline` (201 antes de T0) y `committed` contados por mayoría tras T4. | `r3-pixels-reconciliacion.json` (100 registros, todos posteriores a T0 o pendientes en T0) y `r3-chat-sigkill.txt`. | **PARCIAL.** Universo confirmado antes de T0 = 1 + 1. |
| 10 | Control A con un miembro | `docker-compose.r3-control.yml` usa la misma imagen `mongo:7.0.43`, CPU, memoria, caché de 0,5 GB, oplog de 1024 MB, keyfile, `R3_TOPOLOGY=single` y volúmenes propios. `compose-model.py --control` comprueba la paridad. | `prompt06-1-control.txt`: un votante PRIMARY, `journal majority`, RBAC cruzado denegado. | **PASS en el alcance MongoDB.** APIs bajo A y A0 integradas: NOT RUN. |
| 11 | S3 con R3 | `topology_policy` añade `mongo-node-2/3` a destinos, DENY de datos, egreso y membresía exacta de `net-mongo`, y falla si una sonda o un miembro falta (`s3_segmentacion.py:319-329`, `408-410`, `468-476`, `501-503`). El modo `p3` sigue por defecto. | Solo `r3_mongo_cluster.py --mongo-only` (3 × PASS) y la revisión estática (`prompt06-1-correcciones.txt:20-24`). | **PENDIENTE.** |
| 12 | P2, R2 y R4 | P2: 50 ms (config sin cambios), 100, 2 s y cooldown 5 s; el Write-Behind conserva el 200 previo a la persistencia. R2: `/api/health` sigue en 200 y solo añade `persistence_state` (`routes.rs:47`). R4: solo cambió la búsqueda idempotente de Chat. | Unitaria `retry_and_batch_parameters_are_bounded` y unitaria de lote WS (`db/tests.rs:120-144`). APIs sin reinicio en ambos SIGKILL. `CircuitBreakerR4Test` PASS **declarado sin salida original** (N-09). | **PASS** con la reserva de evidencia de R4. |
| 13 | Estado de C1–C7 | Ver §3. | | C1, C2, C5 y C7 APROBADOS. C3 PENDIENTE. C4 y C6 PARCIALES. |
| 14 | Calidad del banco k6 | Ver §4: N-01 a N-04 y N-06. | `k6 inspect` y `test_run.py` declarados PASS. Piloto NOT RUN. | **NO LISTO.** |
| 15 | Preparación de Ubuntu | `R3-UBUNTU-DEPLOYMENT.md` es completo en preparación, aceptación y rollback, pero las líneas 61-62 están rotas (N-05). | No hay ejecución. | **LISTO para el piloto**, tras corregir N-05. |

## 3. Hallazgos de la auditoría inicial: corregidos y pendientes

### 3.1 Corregidos

| Hallazgo inicial | Corrección | Verificación propia | Estado |
|---|---|---|---|
| **P1-01.** Un evento admitido podía expirar sin intento | C1 | El presupuesto empieza en el primer intento. Admisión limitada por edad (16 s), conteo (10 000) y bytes (16 MiB). La reserva vive hasta el estado terminal (`_slot`, `_bytes` y `_age` en `PendingPixel`, `db.rs:126-136`). `abandon` cuenta FAILED/UNKNOWN y libera la capacidad (`worker.rs:285-298`, prueba `:475-489`). | **CORREGIDO** |
| **P2-01.** Un `prepare_rejected` amplio bloqueaba permanentemente | C5 | Solo la autenticación, la URI y las opciones inválidas, y los códigos 13 y 18, bloquean. El resto de errores de inicialización da `prepare_command`, con backoff de 5 s (`db.rs:613-674`, `worker.rs:233-236`). `/health` muestra `blocked`, `retrying` u `ok` sin cambiar el 200. | **CORREGIDO**, con observación N-07 |
| **P2-02.** El smoke de failover no ejercía reintentos | Revalidado | SIGKILL real, `retries=2`, `server_selection` registrado y cero FAILED/UNKNOWN. | **CORREGIDO** (preliminar) |
| **P2-04.** Duplicado de Chat leído con visibilidad local | C7 | `findConfirmedDuplicate` usa `Query.withReadConcern(ReadConcern.MAJORITY)` tanto en la búsqueda previa como tras `DuplicateKeyException` (`ChatService.java:92`, `120-131`). Spring Boot 3.4.13 (Spring Data MongoDB 4.4) aplica el read concern de `Query`. Si el duplicado aún no es mayoritario, la excepción sale como `DataAccessException` y produce 503, que el cliente reintenta. | **CORREGIDO** |
| **P2-05.** Compose podía revivir nodos durante la degradación | C6 | Los scripts operan sobre el ID con etiquetas verificadas, fijan `--restart=no`, restauran en `finally` y no invocan Compose durante el fallo (`prompt06_failover.py:115-181`, `run.py:172-220`). | **CORREGIDO** en smoke. Bajo carga, NOT RUN. |
| **P2-06.** Control no comparable | C4 | El control A tiene paridad con PSS. A0 tiene un overlay con la misma imagen, CPU, memoria y caché (`compose.a0.yml`), y la diferencia de garantías queda documentada. | **CORREGIDO** en el modelo. Ejecución integrada pendiente. |
| **P2-07.** Observabilidad insuficiente | C2 | `/internal/r3/persistence` solo por loopback (`routes.rs:52-60`) expone: edad de la operación más antigua, primeros intentos, espera en cola, rechazos por causa, obsoletas separadas de transitorias, flush y recuperación. | **CORREGIDO**, con observaciones N-08 |
| **P3-02.** El cooldown se consumía con 503 | C1 | La reserva ocurre antes del cooldown, y las unitarias confirman `get_remaining == 0`. | **CORREGIDO** |
| **P3-05.** Etiquetas de imagen flotantes | C4 | `R3_MONGO_IMAGE` vale `mongo:7.0.43` por defecto en PSS, A y A0. El `mongo:7` del despliegue standalone base se conserva por diseño. | **CORREGIDO** en R3 |

### 3.2 Pendientes de la auditoría inicial

| Hallazgo | Estado | Qué falta |
|---|---|---|
| **P2-03.** S3 sobre R3 (C3) | PENDIENTE | Ejecutar `s3_segmentacion.py --topologia r3` y S1–S5 con el stack integrado y TLS. |
| **P2-08.** Throughput secuencial con majority y journal | Sin medir | Piloto B. La cota de ≤ 5,9 ms por escritura sugiere μ ≥ 170 escrituras/s en Docker Desktop, sin validar en la VM. |
| **P3-04.** Secretos visibles en `docker inspect` | Sin cambios | Las URIs con credenciales siguen en el entorno de `chat-api` y `pixels-api`. Las evidencias sí están saneadas (`[URI-MongoDB]`). Riesgo aceptado en laboratorio; documentarlo. |
| **P3-06.** Semántica multiinstancia (gana la época mayor, sin fencing) | Sin cambios | Documentado. R2 no escala `pixels-api`. |
| **P3-09.** Divergencia RAM/BD tras FAILED | Sin cambios | Inherente al Write-Behind. Contabilizado y documentado. |
| **P3-10.** `rendimiento/boards/.local/` sin rastrear | Sin cambios | `rendimiento/boards/resultados/` tampoco está rastreado y pertenece a otro trabajo de rendimiento. Ninguno de los dos va en el commit de R3. |
| **P3-13.** Sin `.dockerignore` | Sin cambios | Contexto `./pixels-module` sin filtro. No bloquea. |
| **T8.** Pérdida de quórum | NOT RUN | Es criterio de aceptación del piloto (§6). |

## 4. Hallazgos nuevos

Mantengo la escala P0–P3 de la revisión inicial. No hay P0 ni P1 en el código de R3. Los defectos nuevos relevantes están en el banco experimental y en el runbook. No afectan la corrección de R3, pero invalidarían la matriz definitiva.

### N-01 · P2, bloqueante para k6 definitivo · El rate limiting del gateway domina la carga

- **Evidencia:**
  - `gateway/templates/default.conf.template:12` aplica `set $rl_key $gw_client_ip` al servidor público.
  - `api-routes.conf.template:116` y `:133`: Chat y Pixels comparten `limit_req zone=api` por IP.
  - `docker-compose.yml:80-81` fija `RATE_LIMIT_API=30r/s` y `BURST=60` por defecto.
  - `hardening.conf.template:23`: `limit_conn conn ${LIMIT_CONN_PER_IP}`, con 60 por defecto (`.env.example:58`).
  - `workload.js:50-62` envía las dos solicitudes desde una sola IP de loopback (`run.py:83-89` exige loopback).
- **Reproducción:**
  - Cada VU emite 2 solicitudes cada ≥ 5 s, es decir 0,4 r/s.
  - Con unos 75 VUs se alcanzan 30 r/s.
  - Con más de 30–60 VUs, las conexiones keep-alive de k6 alcanzan `limit_conn`.
  - A partir de ahí aparecen 429.
- **Impacto:**
  - La capacidad estimada de Pixels (μ ≥ 170/s, unos 850 VUs con Z = 5 s según la ley de Little) queda un orden de magnitud por encima del límite.
  - A0, A, B y C mostrarían la misma rodilla, la del gateway, y la comparación de R3 quedaría vacía.
  - El runbook dice "mantener los límites constantes" y solo pide registrar los 429.
- **Corrección mínima:** el equipo debe registrar una decisión explícita. Dos opciones:
  - (a) usar en el fixture de rendimiento los mismos valores elevados de `RATE_LIMIT_API`, `RATE_LIMIT_API_BURST`, `LIMIT_CONN_PER_IP` y `LIMIT_CONN_WS_PER_IP` para A0–D. El mecanismo ya está previsto (`10-hardening.conf.template:87-88`). S2 se verificaría por separado con los valores por defecto;
  - (b) mantener S2 y declarar que el experimento mide el sistema con su gateway.

  No se modifica ningún parámetro sin esa decisión.
- **Prueba:** piloto B al mayor nivel de VUs previsto, con 429 por debajo del 1 % de las solicitudes y la rodilla atribuida a un recurso del backend en `resources.jsonl`.

### N-02 · P2, bloqueante para k6 definitivo · El observador corre dentro del sistema medido y su costo crece con la carga

- **Evidencia:**
  - `run.py:318` elige como origen del observador un nodo MongoDB, y `run.py:106-110` ejecuta `mongosh` dentro de ese contenedor, que tiene 1 CPU y 1 GiB (`docker-compose.r3.yml:9-10`).
  - Cada 0,9 s, `OBSERVER` (`run.py:146-168`) lee **todos** los mensajes y píxeles de la ejecución con read concern majority. En Pixels la consulta usa una regex sobre `author` sin índice, lo que obliga a recorrer la colección. Imprime el conjunto completo cada vez.
  - Con 2500 VUs se llega a 30 000 identificadores por servicio en cada muestra.
- **Impacto:**
  - Consume CPU y memoria del mismo cgroup que `mongod`, con riesgo de OOM del nodo e incluso de inducir un failover en B.
  - Las lecturas majority compiten con las escrituras medidas.
  - La resolución temporal se degrada a medida que crece la ejecución.
  - En A y A0, el único nodo carga además con el observador.
- **Corrección mínima:**
  - Ejecutar el observador en un contenedor propio unido a `net-mongo`, con límites fijos iguales en A0–D (el patrón ya existe en `prompt06-chat-failover.py:30-49`).
  - Hacer consultas incrementales, por ejemplo con `r3Sequence > último` o `_id > último`.
  - Medir el costo del observador en el piloto.
- **Prueba:** piloto B con y sin observador. La diferencia en P95 y en la CPU de MongoDB queda bajo un umbral declarado de antemano, y no hay OOM ni cambio de PRIMARY en `majority.jsonl`.

### N-03 · P2 · Sin espera de drenaje antes del resumen (A, B y C)

- **Evidencia:** `run.py:378` hace `time.sleep(6)` y luego resume. `summarize` reporta `admitted_without_final_confirmation` con el último snapshot (`run.py:258`, `283-284`). El warm-up sí espera `pending == 0` (`run.py:349-350`), pero la medición no.
- **Impacto:** cerca de la saturación, la cola admite eventos de hasta 16 s de antigüedad. Esos eventos pendientes aparecerían como admitidos sin confirmación final, lo que confunde drenaje con pérdida. El runbook promete registrar el drenaje por separado, pero el código no lo hace.
- **Corrección mínima:** esperar `pending == 0` y la última muestra majority posterior, con un tope declarado. Registrar `drain_ms` y los pendientes al tope.
- **Prueba:** caso nuevo en `test_run.py` y piloto saturado con `admitted_without_final_confirmation == 0` tras el drenaje.

### N-04 · P2 · La medición de T1 no es fiable

- **Evidencia:**
  - Chat: `prompt06-chat-failover.py:75-78` toma T1 *después* de que `sandbox.roles()` observe el cambio (consultas `docker exec` lentas mientras hay un nodo caído). El resultado fue T1 = +25 360 ms, posterior a T2 = +5870 ms (`r3-chat-sigkill.txt`).
  - Banco: `run.py:148-151` y `391-393` obtienen T1 del bucle de 0,9 s con `serverSelectionTimeoutMS=1800`, lo que da una resolución de unos 0,9–2,7 s.
- **Impacto:** T1 no puede usarse para separar el tiempo de elección del tiempo de recuperación del consumidor. El script de Pixels sí lo hace bien: `hello` directo cada 100 ms a cada superviviente (`prompt06_failover.py:34-75`).
- **Corrección mínima:** reutilizar en el banco y en Chat un sondeo `hello` dedicado con `directConnection`, de ≤ 100 ms, y exigir `T0 ≤ T1 ≤ T2/T3`, como ya hace `prompt06_failover.py:151`.
- **Prueba:** tres pilotos D con `T0 ≤ T1 ≤ min(T2, T3)` y la resolución reportada.

### N-05 · P2 · Comandos rotos en el runbook de Ubuntu

- **Evidencia:** en `R3-UBUNTU-DEPLOYMENT.md:61-62`, las continuaciones de línea `\` se convirtieron en ` + `:
  - `python3 security-tests/s1_tls.py +  --base …`
  - `docker exec "…" +  wget -qO- …`
- **Reproducción:** al copiarlos tal cual, argparse rechaza `+` y `docker exec` intenta ejecutar `+`.
- **Impacto:** la aceptación integrada S1 y la lectura de métricas fallan en el primer intento, o se acaban marcando como NOT RUN.
- **Corrección mínima:** restaurar `\` y el salto de línea.
- **Prueba:** extraer los bloques `bash` y pasar `bash -n` y `shellcheck`. Después, ejecución en la VM.

### N-06 · P2 · El workload acopla Chat y Pixels en un solo ciclo cerrado

- **Evidencia:**
  - `workload.js:50-74` usa un `http.batch` con las dos APIs y `sleep(5)` por iteración, de modo que el servicio más lento fija la tasa de ambos.
  - Chat usa un solo emisor, un solo tablero y un solo token, y cada mensaje consulta el PDP de Colaboración.
- **Impacto:**
  - La latencia del PDP o del bulkhead de R4 reduce la tasa de Pixels.
  - La rodilla no puede atribuirse a la replicación sin un análisis adicional.
  - La ley de Little por servicio queda contaminada por el tiempo de respuesta del otro servicio.
- **Corrección mínima:** dos escenarios k6 independientes, uno por servicio, con su propio nivel de VUs, o `constant-arrival-rate` con usuarios únicos que respeten el cooldown. Si se mantiene el acoplamiento, documentarlo como decisión.
- **Prueba:** piloto con tasas por servicio independientes y la utilización de cada servicio reportada por separado.

### N-07 · P3 · Los conflictos deterministas de `prepare` se reintentan indefinidamente

- **Evidencia:** `classify_code` asigna cualquier código desconocido durante la inicialización a `prepare_command` (`db.rs:670`), incluidos 85/86 (conflicto de opciones o claves del índice) y 11000 al construir el índice único sobre datos con `(x,y)` duplicados. La unitaria los fija como recuperables (`db/tests.rs:207-224`).
- **Impacto:**
  - Una configuración imposible queda en `retrying` para siempre.
  - Las admisiones se cierran a los 16 s con 503.
  - Ni `/health` ni `/internal/r3/persistence` exponen la causa; solo el primer `warn`.

  El código R3 no tiene ninguna ruta que produzca esos datos, por eso es P3.
- **Corrección mínima:** exponer `last_error_reason` y su conteo en las métricas internas.
- **Prueba:** unitaria con el código 85 que verifique el motivo expuesto.

### N-08 · P3 · Métrica constante

- **Evidencia:** `expired_before_first_attempt` siempre vale 0 (`db.rs:280-281`). Es una afirmación de diseño, no una medición.
- **Corrección mínima:** retirarla o calcularla.
- **Prueba:** ninguna adicional.

### N-09 · P3 · Evidencia declarada sin salida original y sin vínculo con el código

- **Evidencia:**
  - "17 unitarias", Clippy, `CircuitBreakerR4Test`, `k6 inspect` y `test_run.py` solo aparecen como líneas resumen (`prompt06-1-correcciones.txt:16-18`, `27-28`; `r3-checkpoint-cierre.txt:21-24`).
  - `prompt06-1-replay.txt` (15:17) informa "12 filtered out", mientras que `prompt06-1-fifo100.txt` (15:24) informa "13 filtered out". `db/tests.rs` se modificó a las 15:18, así que la prueba de replay corrió sobre una versión anterior del archivo de pruebas. El código productivo no cambió (`db.rs` y `worker.rs` son de las 14:57).
  - Sin commit, nada vincula las evidencias con un árbol de código concreto.
- **Comprobación de coherencia:** 7 + 2 ignoradas en `db/tests.rs`, 5 en `worker.rs` y 5 previas suman 17 ejecutadas, lo que concuerda con la cifra declarada.
- **Corrección mínima:** en el piloto, guardar las salidas crudas junto con `git rev-parse HEAD` y un SHA-256 del árbol `src/`.
- **Prueba:** un manifiesto de evidencia por ejecución.

### N-10 a N-14 · P3 · Calidad menor

- **N-10.** `docker-compose.r3-control.yml:1-2` tiene caracteres perdidos ("Condici?n", "vol?menes"), en contra de la afirmación "UTF-8 comprobado". `security-tests/s3_segmentacion.py` tiene CRLF en el árbol de trabajo (`core.autocrlf=true`); conviene verificar con `git ls-files --eol` antes del commit.
- **N-11.** `R3-DISENO.md:130` aún dice que agotar "el presupuesto" produce un 503. Lo que produce el agotamiento del presupuesto es FAILED o UNKNOWN de un evento ya admitido. El 503 corresponde a edad, capacidad, cierre o configuración inválida.
- **N-12.** `r3-checkpoint-cierre.txt` se titula "Prompt 18.1", una numeración inconsistente con la serie 06.x.
- **N-13.** Los rechazos por WebSocket, ahora también por backpressure, siguen siendo silenciosos (`ws.rs:87-91`, `debug!`). El frontend coloca por WS, así que el usuario no recibe aviso. El mecanismo es previo a R3; documentarlo como decisión.
- **N-14.** `persistence_state` usa snake_case en un JSON de salud que, por lo demás, usa camelCase (`models.rs:65`). Es un cambio aditivo del contrato; documentarlo.

## 5. Evidencia de cada PASS

| PASS | Fuente original | Línea o dato que lo sostiene | Tipo |
|---|---|---|---|
| Cola > 20 s sin intento | `prompt06-1-failover.txt` | `cola >20 s: 21094 ms, primer intento pendiente`. Primer resumen: `first_attempts=1 confirmed=1 failed=0 flush_ms=22151` | Smoke con MongoDB real |
| 503 por antigüedad | `prompt06-1-failover.txt` y `db/tests.rs:303-345` | `rejected_age=1`, canvas con índice 4 y `pending_batch == 1` | Smoke y unitaria |
| Recuperación sin reiniciar | `prompt06-1-failover.txt` | `snapshot persistido integrado restored=9` y `connected=true reason="primary_reachable"` | Smoke |
| Majority y FIFO de 100 | `prompt06-1-fifo100.txt` | `single_flush_confirms_one_hundred_individual_records_in_fifo_order … ok` | Prueba contra rs0 |
| Replay obsoleto | `prompt06-1-replay.txt` | `rs0_replay_and_stale_write_keep_the_newest_version … ok` | Prueba contra rs0 |
| SIGKILL de Pixels | `prompt06-1-failover.txt` | T0/T1/T3/T4 y `100/100, sin duplicados; reintentos=2, transitorios=2, unknown=0`. Resumen `accepted=101 confirmed=101 failed=0 unknown=0` | Failover preliminar |
| Reconciliación de Pixels tras T4 | `r3-pixels-reconciliacion.json` | `confirmadas: 100, faltantes: 0, duplicados: 0`, época 7 y secuencias 2–101 | Lectura majority |
| SIGTERM y drenaje | `prompt06-1-failover.txt` | `accepted=102 confirmed=102 … phase="shutdown"` | Smoke |
| Idempotencia de Chat | `prompt06-1-chat.txt` | `Tests run: 1, Failures: 0`. Aserciones en `ChatR3IntegrationTest.java:96-120` | Integración con rs0 |
| SIGKILL de Chat | `r3-chat-sigkill.txt` | `T2−T0=5870 ms`, `status=201`, `2/2 duplicates=0` | Failover preliminar |
| Control A | `prompt06-1-control.txt` | `1 votantes, journal majority` y `PRIMARY` | Bootstrap real |
| Contención de MongoDB | `prompt06-1-correcciones.txt:20-23` | 3 × `red interna, sin puertos publicados, keyfile 999:999:0400` | Sonda Mongo-only |
| Rust: check, test, Clippy y release | `prompt06-1-correcciones.txt:16` | Solo línea resumen | Declarado (N-09) |
| `CircuitBreakerR4Test` | `prompt06-1-correcciones.txt:18` | Solo línea resumen | Declarado (N-09) |
| k6 inspect y `test_run.py` | `r3-checkpoint-cierre.txt:21-24` | Solo líneas resumen | Declarado (N-09) |

Las ejecuciones descartadas no se incorporaron como PASS:
- el contenedor de Chat que salió con 1;
- las dos consultas fallidas de la reconciliación de Pixels.

El checkpoint las identifica de forma explícita.

## 6. Criterios de aceptación del piloto integrado (Ubuntu)

El piloto es la puerta previa a la matriz definitiva. Se aprueba si se cumplen todos estos puntos:

1. **Arranque.** `mongo-keyfile-init` y `mongo-rs-init` terminan con código 0. Queda un PRIMARY con dos SECONDARY y los 17 servicios originales más los 4 de R3 en ejecución. Se registran los digests de las imágenes y `git rev-parse` con un hash del árbol de trabajo (N-09).
2. **Seguridad:**
   - `r3_mongo_cluster.py --project p4r3cluster` en modo completo, sin `--mongo-only`: PASS.
   - `s3_segmentacion.py --topologia r3`: PASS con matriz TCP completa, egreso y membresía exacta.
   - `s3_segmentacion.py` en modo `p3` contra el despliegue base: sigue en PASS.
   - S1, S2, S4 y S5: PASS sin relajar ninguna verificación.
3. **Regresión de compañeros:**
   - Liveness de R2 en 200 durante la caída de MongoDB.
   - `CircuitBreakerR4Test` con salida cruda guardada.
   - Ventana WS de 50 ms, lote de 100 y cooldown de 5 s observados por la API.
4. **Banco:**
   - N-01 decidido y registrado.
   - N-02, N-03 y N-04 corregidos.
   - N-05 corregido.
   - N-06 decidido.
   - Un piloto por condición (A0, A, B, C y D) a un nivel bajo y a uno alto, fuera de la matriz.
5. **D (SIGKILL bajo carga).** `T0 ≤ T1 ≤ T2/T3`, RTO de Chat y de Pixels ≤ 10 s, cero reinicios de las APIs, víctima no reiniciada antes de T3 y reintegración con un retraso de optime < 1 s.
6. **RPO.** Para cada condición C y D:
   - cero confirmados antes de T0 perdidos o con versión cambiada;
   - cero 201 de Chat anteriores a T0 sin copia única;
   - universo previo a T0 ≥ 100 identificadores por servicio;
   - pendientes en RAM reportados aparte.
7. **T8, pérdida de quórum.** Durante la pérdida:
   - cero CONFIRMED;
   - 503 por antigüedad en Pixels y 503 en Chat;
   - ningún éxito falso.

   Tras recuperar la mayoría: reanudación sin reinicio y conciliación `accepted = confirmed + failed + unknown + pending`.
8. **Recursos.** Sin OOM ni swap en la VM. CPU del generador por debajo del 70 %. 429 por debajo del 1 %, o atribuidos según la decisión de N-01.

## 7. Riesgos para el despliegue en Ubuntu

| Riesgo | Por qué | Mitigación |
|---|---|---|
| Memoria (8 GB) | Tres `mongod` con 1 GiB cada uno, más Chat (JVM), cuatro PostgreSQL, RabbitMQ, gateway, el resto del stack y k6 con hasta 2500 VUs | Medir la línea base en reposo. Limitar los VUs según el piloto. Activar alertas de swap. |
| CPU (4 vCPU) | 3 CPU nominales para MongoDB en B/C/D frente a 1 en A. El generador y el observador compiten con el sistema medido. | Reservar CPU para k6. Aplicar N-02. Reportar la utilización por contenedor. |
| Pool de direcciones de Docker | Ya se agotó en Docker Desktop. Cada proyecto crea varias redes. | Un solo proyecto activo por condición, o `default-address-pools` definido de antemano. |
| Rate limiting | N-01 | Decisión explícita. |
| Relojes | T0 viene del daemon, T1–T3 de los contenedores y `sent` de k6 en el host | Ejecutar k6 en la misma VM, como exige el runbook. Registrar la sincronización NTP. |
| Comandos del runbook | N-05 | Corregir antes de usarlos. |
| Builds | El Dockerfile base de A0 compila sin `Cargo.lock`. `Dockerfile.r3` usa `--locked`. | Conservar los digests de A0, como indica el runbook. |
| Finales de línea | Scripts Bash en LF (verificado: 0 CR). Python S3 con CRLF en Windows. | `git ls-files --eol` antes del commit. |
| Dominio de fallo | Tres nodos en una VM comparten host y disco | Ya documentado. Fuera del escenario. |
| Secretos | Las URIs quedan visibles en `docker inspect` (P3-04) | Directorio `0700`, `.env` en `0600` y evidencias saneadas, como ya se hace. |

## 8. Bloqueos restantes

**Para iniciar el piloto integrado:** solo N-05 (trivial) y disponer de la VM. C1–C6 son suficientes para empezar el piloto.

**Para la experimentación definitiva (k6):**
1. S3 en modo R3 y S1–S5 integrados en PASS (cierra C3).
2. N-01, decisión sobre el rate limiting del gateway.
3. N-02, aislar el observador.
4. N-03, esperar el drenaje.
5. N-04, T1 fiable.
6. Pilotos de A0/A (APIs integradas), C y D con restauración y reconciliación (cierra C4 y C6 bajo carga).
7. T8, pérdida de quórum.

N-06 debe quedar decidido antes de la matriz. N-07 a N-14 no bloquean.

## 9. Recomendación

Avanzar al **piloto integrado en Ubuntu**, no a la experimentación definitiva.

- El código de R3 corrige P1-01 y los P2 que le correspondían, sin P0 ni P1 nuevos.
- Lo que falta es validación integrada (S3, S1–S5, A0/A, C, D y T8) y corregir el banco (N-01 a N-04).
- Ejecutar la matriz k6 con el banco actual produciría una rodilla del gateway y no de MongoDB, con un observador que perturba el sistema medido.
- Los RTO de 7,0 s y 5,9 s son alentadores, pero son una muestra única, sin carga y en Docker Desktop. No deben reportarse como cumplimiento del escenario.

## 10. Conclusión

| Criterio | Resultado |
|---|---|
| P1 | **APROBADO** |
| C1-C6 | **PARCIAL** (C1, C2 y C5 aprobados; C3 pendiente; C4 y C6 sin validación integrada ni bajo carga) |
| C7 | **APROBADO** |
| PERSISTENCIA | **APROBADA** |
| FAILOVER | **OBSERVADO** (n=1 por consumidor, sin carga; T1 de Chat inválido; D y T8 NOT RUN) |
| RPO | **PARCIAL** (universo previo a T0 de 1 + 1) |
| S3 | **PENDIENTE** |
| LISTO PARA UBUNTU | **SI** (tras corregir N-05 del runbook) |
| LISTO PARA K6 DEFINITIVO | **NO** (N-01 a N-04, S3/S1–S5, pilotos C/D y T8) |
