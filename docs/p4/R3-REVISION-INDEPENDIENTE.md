# R3 — Revisión independiente (Prompt 06)

**Escenario:** R3 — Cluster Pattern (MongoDB Replica Set `rs0`).
**Responsable del escenario:** Marlon David Pabón Muñoz · Equipo 1e · Arquitectura de Software 2026-II.
**Rama:** `feat/p4-Marlon-tarea` · **SHA base:** `c1557b80b43a3092bb347a975adeed18074e8212`.
**Fecha de la revisión:** 2026-12-11.
**Naturaleza:** auditoría independiente asistida por IA (Claude Code), del código y las evidencias que dejó Codex en los Prompts 04, 05 y 05.1. La revisión fue **estática**: lectura del árbol de trabajo, `git diff` contra el SHA base y lectura de las evidencias versionadas. No se ejecutaron builds, pruebas ni comandos Docker. Tampoco se modificó código productivo. Este archivo es el único creado.

> Convención: `archivo:línea` se refiere al árbol de trabajo actual (sin commit). "Evidencia" significa un archivo en `docs/p4/evidencia/R3/`.

---

## 1. Resumen ejecutivo

La infraestructura del Replica Set está bien construida. La configuración PSS tiene votos y prioridades iguales, `electionTimeoutMillis=3000`, `writeConcernMajorityJournalDefault=true`, keyfile `999:999 0400` en un volumen de solo lectura, ningún puerto publicado, usuarios separados con `readWrite` en su propia base, un bootstrap autenticado e idempotente y un guard de identidad de volúmenes. Las evidencias de Prompt 04 respaldan estas afirmaciones (arranque limpio, repetición del bootstrap y rechazos del guard).

En Pixels, el modelo de durabilidad es **correcto por construcción**. Un evento solo pasa a CONFIRMED con `modified_count>0` o un `upserted_id` bajo `w:majority, j:true`, o tras una lectura `majority` de la marca exacta `(r3Epoch, r3Sequence)`. Un mutex de admisión serializa el orden de admisión, canvas, difusión WS y cola. La condición `(época, secuencia)` impide que un reintento tardío restaure un color antiguo. **No se encontró ningún camino que contabilice como confirmada una escritura no durable.** No hay hallazgos P0.

El defecto principal (**P1-01**) está en la **admisión**. Se limita por número de eventos (10 000) y no por el presupuesto de 20 s. Un evento admitido (HTTP 200 o difundido por WS) puede caducar en la cola **sin ningún intento de escritura**, aunque MongoDB esté sano. Ocurre cuando la tasa de admisión supera la capacidad del worker secuencial (`majority+journal`, una escritura a la vez), o tras un failover que deja una cola larga. Esto choca con el criterio formal `failed_total = 0` del escenario D y puede hacer colapsar el throughput durable al pasar la rodilla.

La evidencia es más débil de lo que sugiere el reporte. En el smoke de failover, la escritura "durante el fallo" **no pasó por el camino de reintentos** (`retries=0`, `transient` sin cambios, `flush_ms=45`). El fallo se provocó con `docker stop --time 0`, no con SIGKILL, y no se midió el tiempo. Las "13 pruebas Rust" incluyen 5 pruebas previas del motor de canvas que no pertenecen a R3. La S3 original **fallará** sobre el stack R3 (membresía de `net-mongo`) si no se parametriza. La condición de control **A** no es reproducible todavía (no existe overlay, la caché de WiredTiger difiere y el `Dockerfile` base no usa `Cargo.lock`).

**Conclusión:** R3 está bien encaminado y no presenta defectos críticos. Antes de las mediciones definitivas hacen falta: (1) una corrección mínima de admisión consciente del presupuesto, o una decisión explícita y medida al respecto; (2) observabilidad suficiente para medir el RTO y el RPO de Pixels; (3) la parametrización de S3 sin debilitarla; (4) el overlay de la condición A.

---

## 2. Infraestructura

| Aspecto | Verificación en código y evidencia | Resultado |
|---|---|---|
| Configuración `rs0` | `rs-init.js` `replSetInitiate` con 3 miembros, `votes:1, priority:1`; `validateConfig` exige `arbiterOnly=false`, `hidden=false`, `secondaryDelaySecs=0`, `electionTimeoutMillis=3000`, `heartbeatIntervalMillis=2000`, `writeConcernMajorityJournalDefault=true` | OK |
| Tres miembros con datos | Tres volúmenes independientes (`pixels_mongo_data`, `mongo_r3_node2_data`, `mongo_r3_node3_data`); `prompt04-arranque-limpio.txt` lista los tres montajes | OK (el REPARTO original preveía un árbitro; PSS es superior en durabilidad) |
| Write Concern | Por defecto del cluster `majority` verificado con `getDefaultRWConcern`; URIs `w=majority&journal=true`; Pixels fija `w:majority, j:true, wtimeout 2 s` (`db.rs:117-123`); Chat `MAJORITY.withJournal(true)`, `wtimeout 5 s` | OK |
| Retryable writes | `retryWrites=true` en las URIs y `retry_writes=Some(true)` en Rust | OK. Ver §5: el driver aplica un reintento interno y la aplicación, los suyos |
| Autenticación interna | `--keyFile`, `enableLocalhostAuthBypass=false`; bootstrap comprueba que los tres miembros niegan `replSetGetStatus` sin credenciales | OK |
| Separación de usuarios | `createUser` con un único rol `readWrite` sobre su base; `probeApp` comprueba la denegación cruzada y la de `admin` (lectura y `update` vacío) | OK |
| Bootstrap desde volúmenes vacíos | `prompt04-arranque-limpio.txt`: cinco volúmenes `fresh_*`, initiate, P+S+S, `replicaSetId` registrado | OK (Docker Desktop) |
| Bootstrap idempotente | Reejecuciones de `keyfile-init` y `rs-init` → "configuración existente verificada" con el mismo `replicaSetId` | OK |
| Guard de volúmenes | `prompt04-guard.txt`: rechaza un standalone y un volumen mal asignado, y conserva el keyfile | OK |
| MongoDB 7 | `7.0.43` (`prompt04-mongodb.txt`) | OK. La etiqueta `mongo:7` es flotante (P3-05) |
| Compose 2.2.3 | La concatenación de arrays de healthcheck está bien diagnosticada. El ajuste base (`docker-compose.yml:350`) solo ejecuta la sonda R3 si existe `/opt/r3/rs-init.sh` | OK |
| Standalone conserva su comportamiento | Sin el montaje R3, el `if` es falso y se ejecuta el ping autenticado original. El resto del servicio no cambia | OK |
| Linux | Scripts `bash` con LF (`.gitattributes`: `mongo/** eol=lf`, `*.sh eol=lf`); se invocan como `bash script`, sin depender del bit de ejecución; `flock`, `stat -c` y `openssl` dentro de `mongo:7` (Ubuntu 22.04) | OK en principio; falta validar en Ubuntu 24.04 |
| Dependencias circulares | keyfile-init → nodos → rs-init → APIs. Es un DAG | OK |

**Comportamiento ante fallos (analizado en el código, no ejecutado):**

- **Reinicio de un nodo:** `restart: unless-stopped`; los datos y el keyfile persisten y el nodo vuelve a unirse sin intervención. `keyfile-init` y `rs-init` no participan.
- **Nodo semilla caído:** los drivers usan URIs con tres hosts y no dependen de la semilla. Sin embargo, `rs-init.js:110-126` contacta directamente con los tres miembros y exige que la semilla responda, y `until(145)` exige P+S+S sanos. Por tanto **el bootstrap no se puede reejecutar con un miembro caído** y, por `depends_on: service_completed_successfully` (`docker-compose.r3.yml:116-129`), **un `docker compose up` de `chat-api` o `pixels-api` arranca de nuevo los miembros detenidos o espera indefinidamente**. Ver P2-05.
- **Reejecución del bootstrap:** es idempotente y verifica la identidad, los roles y la autenticación. Falla en lugar de reconfigurar si el conjunto cambió (comportamiento correcto).
- **Pérdida del volumen de un miembro:** `keyfile-init.sh:51` aborta ("perdió los datos de un conjunto registrado"). No hay un procedimiento de resincronización inicial de un miembro; el README remite a restaurar desde un respaldo. Ver P3-07.
- `prompt04-mongodb.txt` contiene `R3 ERROR: rs0 tiene miembros, votación o parámetros incompatibles` entre dos ejecuciones correctas, sin explicación en la evidencia. El arranque limpio posterior no lo repite. Ver P3-03.

**Dominio de fallo:** los tres `mongod` comparten la VM, el disco virtual y el daemon Docker. R3 tolera la caída de **un proceso o contenedor**, no la caída del host ni la del disco. Esto debe declararse en el ADR y en el informe.

---

## 3. Concurrencia en Pixels

**Camino crítico** (`state.rs:78-156`, `db.rs:166-210`, `db.rs:88-102`):

1. `reserve()` toma `admission: std::sync::Mutex` (global) y, con el guard activo, obtiene un `Permit` del `mpsc`, un `slot` y los `user_bytes`.
2. Con el guard aún tomado: cooldown → `canvas.set_pixel` → métricas → push a `pending_batch` (WS a 50 ms) o `broadcast_tx.send` → `commit()`: `admitted.fetch_add` (secuencia) y `Permit::send`.
3. El guard se libera al terminar el bloque. El único `await` (`activities.write()`) va después del `commit`.

| # | Propiedad | Veredicto | Fundamento |
|---|---|---|---|
| 1 | Orden de admisión | OK | Serializado por el mutex de admisión |
| 2 | Orden del canvas | OK | `set_pixel` se ejecuta con el guard tomado |
| 3 | Orden de inserción en la cola | OK | `Permit` reservado y enviado con el mismo guard, y secuencia asignada con él; coincide con el orden de admisión |
| 4 | Orden de confirmación | OK | El worker procesa la cabeza de la `VecDeque` y no avanza hasta un estado terminal (FIFO estricto, `worker.rs:125-195`) |
| 5 | Orden de difusión WS | OK | El push a `pending_batch` y el `broadcast` también ocurren con el guard |
| 6 | Deadlocks | Ninguno | Orden de locks: `admission` → `pending_batch` / shard de DashMap. El broadcaster toma solo `pending_batch`. `merge_snapshot` y `close_admission` toman solo `admission`. No hay inversiones |
| 7 | Locks a través de `await` | Ninguno | `MutexGuard` no es `Send`; el compilador lo impediría en handlers de Axum. El bloque no contiene `await` |
| 8 | Carreras con worker, REST, WS y apagado | OK | `close_admission` espera al guard; después `rx.close()`. Los eventos con `commit` previo quedan en el canal y se drenan |
| 9 | Liberación de capacidad | OK | `OwnedSemaphorePermit` dentro de `PendingPixel`: se libera al hacer `pop_front` o `drop`. Si el cooldown falla, el `Admission` se descarta sin `commit` y libera todo |
| 10 | Memoria acotada | OK | ≤ 10 000 eventos (canal y `slots`) y ≤ 16 MiB de `user_id`. `touched` (40 000 `bool`) se libera tras la primera fusión |
| 11 | Canal lleno o cerrado | OK funcional | `try_reserve` → `rejected_full` o `rejected_closed` → 503 sin tocar canvas, cooldown ni WS (prueba unitaria) |
| 12 | Cancelación | OK | El handler no tiene puntos de cancelación antes del `commit`. En el worker, `event.ambiguous=true` se fija **antes** del `await` de escritura (`worker.rs:157-163`); si SIGTERM cancela `run()` a mitad de escritura, el evento queda como ambiguo y termina como CONFIRMED o UNKNOWN, nunca como FAILED |

**Conclusión:** el FIFO del worker **sí coincide** con el orden lógico de las actualizaciones aceptadas en concurrencia, porque la secuencia, el canvas, el WS y el envío al canal comparten la misma sección crítica. No se trata solo de una `VecDeque`.

**Observaciones:** el mutex global serializa todas las colocaciones (P3-01; la sección crítica dura microsegundos y la tasa está limitada por el cooldown, así que es un riesgo bajo). Un `panic` con el guard tomado envenenaría el mutex y todos los `expect("admisión de Pixels")` posteriores harían `panic` (P3-01). Solo se ha probado el orden de forma secuencial; ninguna prueba ejecuta `apply_pixel` concurrente sobre la misma coordenada (ver la matriz, caso 8).

---

## 4. Época y secuencia

| Aspecto | Análisis |
|---|---|
| Generación | `find_one_and_update({_id:"pixel_writer"}, {$inc:{epoch:1}}, upsert, After)` en `r3_persistence` (`db.rs:256-269`), con el Write Concern `majority` del cliente. `findAndModify` admite reintento |
| Persistencia | Documento único, con `$inc` atómico. Si la respuesta se pierde y se reintenta, se salta una época. Es inocuo porque solo importa la monotonía |
| Secuencia | Contador `admitted` del proceso (u64 → i64), asignado con el guard (`db.rs:89`). Vuelve a 1 en cada arranque y la época lo desambigua |
| Atomicidad de la escritura | Upsert con pipeline `$replaceWith/$cond` sobre `{x,y}` (`db.rs:403-422`) y orden lexicográfico `(r3Epoch, r3Sequence)`. Índice único `r3_pixel_coordinate` |
| Reinicio | La época nueva es mayor que todas las anteriores, así que cualquier envío tardío del proceso previo queda como no-op |
| Inicio sin MongoDB | `epoch=None`. La admisión sigue abierta; `flush_head` llama a `refresh()` → `prepare()` y no se escribe nada sin época. Los eventos caducan a los 20 s si MongoDB no vuelve. Smoke: PASS |
| Recuperación | `prepare` crea el índice, obtiene la época y lee un snapshot `majority`. `merge_snapshot` no sobrescribe coordenadas marcadas en `touched` |
| Resultado ambiguo | Error de red, timeout o `WriteConcernError` → `ambiguous=true`. El reintento usa la **misma** `(época, secuencia)`, por lo que es idempotente. Un no-op solo se acredita tras leer la marca exacta con `majority` |
| Datos históricos | `$ifNull: ["$r3Epoch", 0]`: los documentos sin versión (P3/P4) se sobrescriben. El smoke lo ejercitó (semilla `insertMany` sin marca → azul confirmado) |
| Colisiones | No existen: la pareja `(época, secuencia)` es única por evento |
| Desbordamiento | `i64::try_from(u64).expect` solo falla tras 2^63 admisiones. Inalcanzable |
| BSON | `x`/`y` como `i64`, igual que la base. La lectura acepta `i32` o `i64`. `$literal` protege `author` frente a `$` (prueba con `"$user-literal"`) |
| Upserts concurrentes | Un `11000` en la escritura se reintenta como no ambiguo. Con un solo escritor FIFO no ocurre |
| Esquema | Campos añadidos `r3Epoch` y `r3Sequence`, colección `r3_persistence` e índice único. No hay campos eliminados. Compatible |

**Caso A rojo, B azul en (10,10):** A=(E,5) y B=(E,6). B no se escribe hasta que A sea terminal (FIFO). Si A quedó UNKNOWN y su operación original llega al servidor después de confirmarse B, `$cond` evalúa `5 < 6` como falso → `$$ROOT` → no-op. **El rojo no se restaura.** Lo mismo ocurre si A pertenece a la época E y B a la E+1. La prueba `rs0_replay_and_stale_write_keep_the_newest_version` lo confirma contra rs0, simulando la época nueva con un `$inc` manual (no con un reinicio real).

**Escritura iniciada antes de un timeout y aplicada después de admitir otras:** las posteriores esperan en la cola. El reintento de la cabeza es idempotente y la ejecución tardía de la operación original es un no-op o equivale a la misma versión. Correcto.

**Rechazo por obsolescencia ≠ confirmación:** un no-op sin marca exacta devuelve `Retry{reason:"version_not_confirmed", ambiguous:true}` (`db.rs:378-382`). **Nunca se acredita**. Sin embargo, se trata como transitorio: consume hasta 5 intentos con backoff, retiene la cola (HOL) y termina como UNKNOWN. Con una sola instancia solo ocurre ante un proceso anterior todavía vivo. Ver P2-07 (observabilidad) y P3-06 (varias instancias).

**Dos instancias sobre el mismo almacenamiento:** gana la **época mayor** (el proceso arrancado más tarde), no la escritura más reciente en el tiempo. Las escrituras legítimas de la instancia antigua sobre coordenadas ya tocadas por la nueva se descartan en silencio (UNKNOWN), con HOL. No hay fencing. El despliegue actual usa una sola instancia y R2 descarta expresamente escalar `pixels-api` (`fragmentos/R2-service-discovery.md:51`). Por eso es una restricción documentada (P3-06) y no una regresión.

---

## 5. Reintentos y presupuestos temporales

Parámetros efectivos: `MAX_ATTEMPTS=5`, `EVENT_BUDGET=20 s` desde `admitted_at` (en `commit`, **incluye el tiempo de cola**), backoff `150·2^n` ms con tope de 2 s (150, 300, 600, 1200, 2000), contado con `consecutive_failures` **global del worker** y no por evento. Driver: `server_selection_timeout=2 s`, `connect_timeout=2 s`, `wtimeout=2 s`. Cada `write` está envuelto en `timeout(min(restante, 2,5 s))` (`db.rs:385`).

| Pregunta | Respuesta |
|---|---|
| ¿Cuándo empieza el presupuesto? | En la admisión (`commit`). La espera en cola lo consume |
| ¿Puede un `await` del driver superar los 20 s? | La escritura no: está acotada por `min(restante, 2,5 s)`, y el `sleep` por `deadline.min(next_attempt)`. **Excepción:** si `epoch=None`, `flush_head` llama a `refresh()` → `prepare()` con un límite propio de 4 s, **no** ligado al plazo del evento (`worker.rs:142-145`). El estado terminal puede llegar hasta unos 24 s después de la admisión. No afecta a la durabilidad (P3-08) |
| Reintentos del driver y de la aplicación | Con `retryWrites`, el driver reintenta una vez dentro de cada intento (`txnNumber`). Cada intento de aplicación es un comando **nuevo**, idempotente por la versión. El timeout de 2,5 s puede cortar el reintento interno; entonces el evento pasa a ambiguo. Correcto |
| Límite efectivo durante un failover | Si cada intento agota la selección de servidor (2 s): intentos en t≈0, 2,15, 4,45, 7,05 y 10,25 s → terminal en **≈12,3 s** (hasta ≈14,8 s con timeouts de 2,5 s). Una caída del PRIMARY de más de ~10 s hace fallar la cabeza **antes** de agotar los 20 s |
| Head-of-line | Sí, por diseño (orden). Mientras la cabeza reintenta, nada avanza. Tras la recuperación, la cola se vacía de forma **secuencial** |
| Lote parcialmente confirmado | Cada evento es terminal de forma individual (`finish_head`). No hay rollback del lote ni duplicados |
| Clasificación | Transitorio: selección, E/S, `WriteConcernError`, códigos de elección (91, 189, 10107, 11600, 11602, 13435, 13436) y de red (6, 7, 89, 262). Ambiguo: escritura sin la etiqueta `NoWritesPerformed`. Permanente: autenticación, 13/18, `InvalidArgument` y **cualquier error de comando no listado durante `prepare`** (`db.rs:493`) → `block_permanently` (P2-01) |
| ¿Retrasa el RTO más de 10 s? | La **primera** confirmación tras la elección tarda aproximadamente: tiempo de elección + descubrimiento + backoff pendiente (≤ 2 s) + espera hasta el siguiente tick (≤ 2 s si el lote no estaba en vaciado). Un evento admitido **después** de T0 se confirma solo cuando se vacía la cola acumulada delante de él. Con λ alto, el RTO de un evento nuevo es aproximadamente T_elección + backlog/μ. Ver P1-01 y §15 |

No se recomienda cambiar parámetros sin medirlos. Lo que falta es acotar la admisión al presupuesto (P1-01).

---

## 6. Durabilidad y RPO

| Estado | Dónde | Significado verificado |
|---|---|---|
| ACCEPTED | `admitted` (en `commit`) | En RAM, en el canvas, difundido por WS y con HTTP 200. **No es durable** |
| PENDING | `MAX_PENDING − slots.available_permits()` | En el canal o en el lote |
| CONFIRMED | `finish_head(Confirmed)` | Solo tras `update_one` `Ok` con `modified>0` o `upserted_id` bajo `w:majority, j:true` (un `WriteConcernError` es `Err`), o lectura `majority` de la marca exacta. **Correcto** |
| FAILED | Sin ambigüedad acumulada, al agotar el plazo o los intentos, o en el `abandon` de los no enviados | Nunca llegó a MongoDB con certeza |
| UNKNOWN | Algún intento ambiguo | Puede o no estar en MongoDB |

- **Contadores:** en reposo, `accepted = confirmed + failed + unknown` (los `rejected_*` no se cuentan como admitidos). El orden `pop_front` → `count` deja una ventana de microsegundos en la que el evento no está pendiente ni contado; es irrelevante en reposo. Si el proceso recibe SIGKILL o el worker hace `panic`, se pierde la reconciliación.
- **HTTP 200 y WS no son persistencia.** El smoke lo comprueba (rojo en MongoDB tras un 200 offline).
- **RPO=0 aplica únicamente a CONFIRMED.** Lo que está en RAM (ACCEPTED o PENDING) se pierde si cae `pixels-api`. El diseño lo declara (`R3-DISENO.md:272`).
- **Estado final frente a historial:** `pixels` guarda solo la última versión por coordenada. La verificación de RPO debe usar **coordenadas únicas por evento** dentro de la ventana de prueba, o bien la reconciliación `D_durables ≥ C_confirmados` y `D ≤ C + U` sobre las coordenadas de la ventana (§15).
- **Divergencia entre RAM y MongoDB:** tras un FAILED o UNKNOWN, el canvas en RAM y los clientes WS conservan el color, pero MongoDB no. No hay compensación y el snapshot del siguiente arranque lo revierte. Es inherente a Write-Behind (P3-09).
- **Chat:** `insert` atómico de mensaje y outbox en un documento, índice único `chat_idempotency`, `majority+journal`. La búsqueda de idempotencia (`ChatService.java:90`) usa el Read Concern **por defecto (`local`)**: una repetición concurrente puede devolver **200** con un documento aún no confirmado por mayoría (P2-04).

---

## 7. Seguridad

| Control | Estado en R3 |
|---|---|
| S1 TLS | No se tocan `reverse-proxy`, `gateway` ni sus certificados (`compose-model.py` verifica que los servicios ajenos a R3 no cambian). Regresión NOT RUN |
| S2 Reverse Proxy | Igual que S1. NOT RUN |
| S3 Segmentación | `net-mongo` interna; nodos solo en `net-mongo`; sin `ports`; `keyfile-init` con `network_mode: none`. **La S3 original falla en R3**: `s3_segmentacion.py:173` espera exactamente `{chat-api, pixels-api, pixels-nosqldb}` y `mongo-node-2/3` aparecerían en "sobran" (P2-03). El complemento `r3_mongo_cluster.py` cubre la membresía exacta, los puertos, el keyfile, TCP desde las APIs (permitido), TCP desde el resto (denegado), RBAC cruzado y el acceso de administración. Solo se ejecutó `--mongo-only` |
| S4 Sesión | No afectada. NOT RUN |
| S5 RBAC | No afectada (no hay cambios en Java). NOT RUN |
| APIs sin root | `verifyApp` (un único rol `readWrite`) y `probeApp` (`admin` denegado) |
| Secretos | Las evidencias y la documentación solo contienen marcadores `${...}`. `rs-init.js` solo imprime `r3Message` o `codeName`. El verificador no imprime URIs y las pasa por entorno. **Persisten en `docker inspect`**: `MONGO_ROOT_PASSWORD` en `mongo-rs-init` (contenedor `Exited` que se conserva) y las URIs con contraseña en `chat-api` y `pixels-api` (patrón previo del proyecto). `docker compose config` las resuelve en claro, aunque `compose-model.py` no las imprime (P3-04) |
| Archivos ajenos sin seguimiento | `rendimiento/boards/.local/` (contiene `perf.env`, `ca.crt` y `owner-id`) y `rendimiento/boards/resultados/` aparecen como `??`. No son de R3 y no deben entrar en el commit de R3 (P3-10) |

**Regresión integrada sin debilitar controles:**
1. Ejecutar la suite S1–S5 original **sin modificar sus aserciones** sobre el stack R3 completo.
2. Añadir a `s3_segmentacion.py` una opción explícita (p. ej., `--topologia r3`) que **amplíe** `EXPECTED_NETWORKS_P3["net-mongo"]` con `mongo-node-2` y `mongo-node-3` y añada ambos como destinos `27017` en la matriz de alcance y en el control de salida a Internet. El modo por defecto debe seguir exigiendo la membresía P3 exacta.
3. Ejecutar `r3_mongo_cluster.py --project <p>` **sin** `--mongo-only`.
4. Conservar la ejecución P3 original sobre la base A0 como control.

---

## 8. Preservación de P2, R2 y R4

Comparado con `c1557b8`:

| Elemento | Base | R3 | Veredicto |
|---|---|---|---|
| P2 · Coalescing WS 50 ms | `PIXELS_BATCH_INTERVAL_MS:-50`, `start_batch_broadcaster` | Sin cambios (`state.rs:158-194`) | Conservado |
| P2 · Lote de 100 | `batch.len() >= 100` → flush | `BATCH_SIZE=100` → `flushing_since` | Conservado (la base también escribía un `update_one` por registro) |
| P2 · Flush de 2 s | `interval(2000 ms)` | `FLUSH_INTERVAL=2 s` | Conservado |
| P2 · Write-Behind | `try_send` con descarte silencioso | Cola acotada, con estados y reintentos | Conservado y reforzado |
| P2 · Cooldown de 5 s | Primera comprobación | Se comprueba **después** de reservar capacidad: con la cola llena responde 503 sin consumir el cooldown | Conservado, con un cambio observable (P3-02) |
| Cambio observable | Con la cola llena: pintado, difundido y **descartado** en silencio | Con la cola llena: **503 en REST** y descarte silencioso en WS (sin pintar ni difundir) | Decisión de integración explícita (`R3-DISENO.md:130`). **El contrato no es idéntico**: aparece un código HTTP 503 nuevo |
| R2 · Liveness | `/api/health` siempre 200 | Igual; `database_connected` refleja la conectividad | Conservado: no hay reinicios por MongoDB |
| R2 · DNS/TTL | `gateway` y `reverse-proxy` | Sin cambios (verificado por `compose-model.py`) | Conservado |
| R2 · Recreación de `pixels-api` | Arranque inmediato | El arranque espera a `prepare` (≤ 4 s si no hay MongoDB) antes de `bind` (`main.rs:47-72`) | Conservado (`start_period` de 20 s) |
| R4 · CB, Bulkhead, Timeout y degradación en Chat | Código Java | **Sin cambios en `chat-module/src/main`**. Solo hay una prueba nueva | Conservado |

**Frontend:** coloca píxeles solo por WS (`usePixelSocket.ts:172-190`) y no pinta de forma optimista. Un 503 de REST no lo afecta. El rechazo por WS ya era silencioso en la base (los cooldowns tampoco se notifican por WS). No hay regresión, pero **k6 por WS no puede observar los rechazos de admisión** (P2-07).

**Atribución:** el coalescing, el write-behind y el cooldown son trabajo previo de Stephan (P2/R2), y el Circuit Breaker y el Bulkhead, de David (R4). R3 no los reivindica. Las 5 pruebas de `tests/pixel_engine_tests.rs` son anteriores a R3.

No se intervino R1 ni PostgreSQL.

---

## 9. Matriz de cobertura de pruebas

El enunciado literal de Prompt 05 **no está versionado** en el repositorio. Los 18 casos se reconstruyen a partir del alcance de Prompt 05 descrito en `R3-DISENO.md` §18, las pruebas existentes y el §5–§11 de este prompt. Si la lista original difiere, conviene volver a mapearla con esta misma clasificación.

Tipos: **E** prueba estática · **U** unitaria · **M** contra MongoDB real · **S** smoke de consumidor · **F** failover preliminar · **I** regresión integrada · **X** experimento definitivo.

| # | Caso | Tipo | Evidencia | Estado |
|---|---|---|---|---|
| 1 | Compila con `--locked` | E | `prompt05-rust.txt` | PASS |
| 2 | Clippy | E | `prompt05-rust.txt` (extracto; sin `-D warnings`, así que las advertencias no fallan) | PASS (con salvedad) |
| 3 | Build optimizado `Dockerfile.r3` | E | `prompt05-rust.txt` | PASS |
| 4 | Cola llena: no toca canvas, cooldown ni WS | U | `full_or_closed_admission_…` | PASS |
| 5 | Cola cerrada: rechazo limpio | U | mismo test | PASS |
| 6 | Capacidad global (canal, worker y bytes) | U | `global_capacity_…` | PASS |
| 7 | Hidratación que respeta `touched` | U | `hydrate_respects_touched_…` (llama a `merge_snapshot` directamente) | PASS |
| 8 | Orden FIFO en la misma coordenada, WS batch y cooldown | U | `same_coordinate_updates_…` — **secuencial**, sin hilos concurrentes | PARCIAL |
| 9 | Lote parcial y estado terminal por agotamiento o plazo | U | `partial_batch_…` (estado manipulado; sin MongoDB) | PASS |
| 10 | Apagado: en vuelo → UNKNOWN, no enviados → FAILED | U | `shutdown_counts_…` (solo `abandon()`; no cubre la cancelación a mitad de escritura) | PARCIAL |
| 11 | Parámetros de backoff y lote | U | `retry_and_batch_parameters_…` (constantes) | PASS |
| 12 | Replay idempotente en rs0 | M | `prompt05-replay.txt` | PASS |
| 13 | Rechazo de escritura obsoleta | M | mismo test; la época nueva se simula con `$inc` y no con un reinicio real | PASS |
| 14 | Arranque offline, recuperación sin reinicio y fusión del snapshot | S | `prompt05-pixels.txt` (2.ª ejecución) | PASS |
| 15 | Failover de Pixels con escritura durante la caída | F | `docker stop --time 0`; `retries=0`, `transient` sin cambios, `flush_ms=45`: **no se ejercitó el reintento**. Sin medición temporal | PARCIAL |
| 16 | SIGTERM y drenaje | S | 1 evento; drenaje confirmado | PASS (1 evento) |
| 17 | Chat: idempotencia y outbox con lectura `majority` | M | `prompt05-chat.txt` (2.º intento, tras corregir el fixture) | PASS |
| 18 | Failover de Chat durante escrituras | F | — | NOT RUN |

Fuera de los 18, sin ejecutar: SIGKILL, pérdida de quórum, reintegración bajo carga, RTO/RPO, S1–S5 integrada, TCP desde las APIs, k6, Ubuntu, arranque durante una elección (T10), apagado con cola grande y concurrencia real en `apply_pixel`.

**Sobre "13 pruebas Rust PASS":** son **8** pruebas nuevas de R3 (`db::tests` ×5, `db::worker::tests` ×3) y **5 previas** (`pixel_engine_tests.rs`, sin diff), más 1 prueba `#[ignore]` ejecutada aparte contra rs0. Las 13 no cubren los 18 casos.

**Resultados invalidados:** la primera ejecución del smoke de Pixels (FAIL por comparar un `int64` BSON como objeto) y el primer intento de Chat (FAIL por el token del fixture) se conservan marcados como FAIL y **no** se usan como PASS. En la primera ejecución de Pixels, sus propios contadores (`accepted=2 confirmed=2 unknown=0`) son coherentes con la explicación del fixture, pero la lectura `majority` que la respalda no figura en el archivo. La compilación interrumpida por la suspensión se repitió y no se reutilizó.

**Lectura del smoke de tres eventos:** 1 evento admitido offline y confirmado al reconectar, 1 admitido tras detener el PRIMARY y confirmado sin errores, y 1 drenado con SIGTERM. Demuestra conectividad, recuperación sin reinicio y la ruta de apagado **con un evento por fase**. No dice nada sobre la carga, la cola, el RTO, el RPO bajo concurrencia ni el camino de reintentos en un failover.

---

## 10. Hallazgos

### P0 — Crítico
Ninguno.

### P1 — Alto

**P1-01 · La admisión no está acotada por el presupuesto temporal: eventos aceptados caducan sin intentar escribirse.**
- **Archivo:** `db/worker.rs:125-137` (`flush_head`: `now >= deadline` → FAILED sin intento), `db.rs:166-210` (`reserve`: solo cuenta capacidad), `db.rs:31` (`MAX_PENDING=10 000`), `worker.rs:8` (`EVENT_BUDGET=20 s`).
- **Evidencia:** el worker escribe **un evento a la vez** con `majority+journal`, así que su capacidad es μ ≈ 1/D_write. La admisión acepta hasta 10 000 eventos sin estimar su tiempo de espera. Si 10 000/μ > 20 s (μ < 500 escrituras/s), un evento admitido con la cola llena caducará **sin llegar a enviarse**, aunque MongoDB esté sano. Esos eventos ya respondieron 200 o se difundieron por WS.
- **Reproducción:** (a) carga sostenida con λ > μ (p. ej., VUs por encima de la rodilla con un cooldown de 5 s: 2 000 VUs ≈ 400 colocaciones/s); (b) un failover de 5–8 s con λ alto, seguido de un vaciado secuencial; (c) prueba sintética con latencia inyectada en la escritura.
- **Impacto:** colapso del throughput durable más allá de la rodilla (el sistema "vacía" la cola fallando eventos), `failed_total > 0` en D (contradice el criterio de `R3-DISENO.md:203`) y un 200 que no se persistirá. No afecta al RPO de lo CONFIRMED.
- **Corrección mínima:** control de admisión consciente del presupuesto. Rechazar (503 `ERROR`) cuando la antigüedad de la cabeza supere `EVENT_BUDGET − margen`, o cuando `pendientes > μ̂·(EVENT_BUDGET − margen)`, con μ̂ medido como una media móvil de confirmaciones por segundo. Así la carga se transforma en 503 visibles en lugar de FAILED invisibles. No cambia el orden ni la durabilidad.
- **Prueba:** unitaria con un `write` simulado lento (o MongoDB con latencia inyectada) y λ > μ: `failed == 0`, `rejected_full > 0` y `accepted == confirmed` en reposo. En k6: por encima de la rodilla, `failed_total` se mantiene en 0 y crecen los 503.
- **Alternativa aceptable si el equipo decide no corregir:** declararlo como decisión explícita (ADR), medir `failed_total` frente a λ y no comprometerse con `failed_total=0` más allá de la rodilla.

### P2 — Medio

**P2-01 · Bloqueo permanente ante errores de inicialización clasificados con demasiada amplitud, sin autorrecuperación ni señal en health.**
`db.rs:493` (`_ if initializing => Configuration("prepare_rejected")`), `worker.rs:178-184` y `worker.rs:247-255`. Cualquier error de comando no listado durante `prepare` (p. ej., `IndexOptionsConflict` 85/86, `ConflictingOperationInProgress` 117 o `IndexBuildAborted` 276 durante una construcción de índice o una elección) cierra la admisión **hasta reiniciar** el proceso. `/api/health` sigue devolviendo `healthy` y R2 no reiniciará. Impacto: Pixels queda en solo lectura de forma indefinida, en contra de "sin reiniciar APIs". **Corrección:** limitar el estado permanente a los errores de autenticación y de URI, tratar el resto de errores de `prepare` como transitorios con un backoff largo y exponer `persistence_state` (`ok`/`retrying`/`blocked`) en `/api/health` sin cambiar su código 200. **Prueba:** T10 (reiniciar `pixels-api` justo tras matar el PRIMARY) y una prueba unitaria de `classify` con los códigos 85, 117 y 276.

**P2-02 · El failover preliminar no ejercitó el camino de reintentos ni midió tiempos.**
`prompt05-pixels.txt` (2.ª ejecución: `retries=0`, `transient=2` constante desde el arranque offline, `flush_ms=45`); `mongo/r3/prompt05-smoke.py:212` (`docker stop --time 0`, SIGTERM seguido de SIGKILL inmediato, que puede iniciar un stepdown). El reporte "Pixels recuperó escrituras sin reiniciarse" es cierto, pero la escritura se realizó **después** de que el driver conociera el nuevo PRIMARY. **Corrección:** en Prompt 07, SIGKILL real sobre el PRIMARY con escrituras continuas y registro de `transient`, `retries`, `unknown` y los tiempos T0–T4 (§15).

**P2-03 · La regresión S3 original falla sobre la topología R3.**
`security-tests/s3_segmentacion.py:173`: membresía exacta de `net-mongo`; los nodos nuevos aparecerán como "sobran". Además, la matriz de alcance solo prueba `pixels-nosqldb:27017`. **Corrección:** el modo de topología explícito descrito en §7, sin relajar el modo por defecto. **Prueba:** S3 en modo P3 sobre A0 → todo OK; en modo R3 sobre B → todo OK y los nuevos destinos denegados desde las zonas ajenas.

**P2-04 · Chat: la búsqueda de idempotencia usa Read Concern `local`.**
`ChatService.java:90` y `:119`. Si una repetición con el mismo `client_message_id` llega al PRIMARY mientras la primera inserción espera la mayoría, recibe **200** con un documento que puede revertirse (rollback) si ese PRIMARY cae antes de replicar. Es una ventana estrecha, pero contradice "RPO=0 para lo confirmado" si un 200 cuenta como confirmación. **Corrección mínima:** leer con `ReadConcern.MAJORITY` en `findByBoardIdAndSenderIdAndClientMessageId`. Si se prefiere no tocar Java (restricción del diseño), el verificador solo debe contar un 200 como confirmado tras una lectura `majority`. **Prueba:** reintentos concurrentes con el mismo id durante un SIGKILL; ningún 200 o 201 sin el documento en `majority` tras la reintegración.

**P2-05 · Operación Compose: las APIs dependen de un bootstrap que exige P+S+S.**
`docker-compose.r3.yml:105-129` y `rs-init.js:110-133`. `docker compose up` de una API reejecuta `mongo-rs-init` y **arranca de nuevo los nodos detenidos**. Si un nodo no puede arrancar, el `up` se bloquea. Esto altera las condiciones C y D y el procedimiento de reintegración. **Corrección mínima (procedimiento):** en los experimentos, usar `docker compose up --no-deps`, o `docker start` y `docker kill` sobre contenedores concretos, y documentarlo en el README. **Prueba:** degradar C sin que ningún comando del verificador reviva el nodo (comprobar `State.StartedAt` del nodo detenido).

**P2-06 · La condición de control A no es reproducible todavía.**
No existe un overlay para A. El `Dockerfile` base (`pixel-backend/Dockerfile`) compila **sin `Cargo.lock`** (el contexto excluye el lock del workspace), así que A0 y A podrían usar dependencias distintas. El standalone base no fija `--wiredTigerCacheSizeGB` (por defecto ≈ 50 % de (RAM − 1 GB) ≈ 3,5 GB en 8 GB), frente a los 0,5 GB por nodo de B. No hay límites de CPU o memoria por nodo. **Corrección:** `docker-compose.r3-control.yml` con la imagen de `Dockerfile.r3`, la misma caché, los mismos límites y la topología A elegida (§14). **Prueba:** el `compose config` de A y B solo difiere en el número de miembros.

**P2-07 · Observabilidad insuficiente para medir el RTO y el RPO de Pixels.**
Los contadores solo aparecen en logs, con un límite de uno cada 2 s (`worker.rs:277-301`). No hay marca temporal por evento confirmado. `transient` mezcla elecciones, obsolescencia y HOL. `version_not_confirmed` (obsolescencia) se cuenta como transitorio ambiguo. k6 por WS no ve los 503. **Corrección:** exponer los contadores y `oldest_pending_age_ms` en un endpoint interno (`/api/pixels/stats` o `/internal/...`), y separar `obsolete` de `transient`. Para el RPO, el verificador debe leer MongoDB con `majority` usando coordenadas o autores únicos (§15). **Prueba:** el verificador reconstruye T3 con una resolución ≤ 200 ms.

**P2-08 · Throughput durable limitado por escrituras secuenciales `majority+journal`.**
Un único worker y un `update_one` por evento con `j:true` sobre un disco virtual dinámico. Las cifras de P2 (D de 5,14 → 2,01 ms) se midieron con la persistencia anterior. Es un **riesgo** que hay que medir, no un defecto demostrado. No se debe optimizar sin datos. Un candidato posterior sería un `bulkWrite` ordenado con las mismas actualizaciones condicionales, que mantiene el FIFO y amortiza `fsync` y la espera de mayoría.

### P3 — Bajo

- **P3-01** Mutex global de admisión (`db.rs:172`): contención en el camino crítico y riesgo de envenenamiento en caso de `panic`. Documentarlo y medir su contención en la rodilla.
- **P3-02** Cambio observable de contrato: 503 sin `Retry-After`. Con la cola llena, el cooldown no se consume y los clientes pueden reintentar en bucle. Documentarlo en el ADR y en la API; valorar añadir `Retry-After`.
- **P3-03** Calidad de las evidencias: `prompt05-rust.txt` es un **extracto**; la línea `R3 ERROR` de `prompt04-mongodb.txt` no tiene explicación; Clippy se ejecutó sin `-D warnings`.
- **P3-04** Secretos visibles en `docker inspect` (`mongo-rs-init` conserva `MONGO_ROOT_PASSWORD`; las APIs, sus URIs). Patrón heredado; restringir el acceso al socket de Docker y valorar `docker compose rm` de los jobs tras el bootstrap.
- **P3-05** Imágenes flotantes (`mongo:7`, `rust:alpine3.20`, `alpine:3.20`). Fijar digests para Ubuntu.
- **P3-06** Varias instancias de Pixels: gana la época mayor y no hay fencing (§4). Declararlo como una restricción de despliegue de una sola instancia.
- **P3-07** No hay procedimiento para volver a sembrar un miembro cuyo volumen se perdió; el guard lo bloquea. Documentar la resincronización inicial controlada.
- **P3-08** `prepare` (4 s) no está acotado por el plazo del evento: el estado terminal llega hasta unos 24 s.
- **P3-09** Divergencia entre RAM o WS y MongoDB tras FAILED o UNKNOWN, sin compensación. Documentarla como característica de Write-Behind.
- **P3-10** `rendimiento/boards/.local/` (con `perf.env`) aparece sin seguimiento. Excluirlo del commit de R3 (añadir solo rutas explícitas).
- **P3-11** `R3-DISENO.md:130` dice que el 503 aparece si "el presupuesto se agota". El presupuesto de 20 s no genera 503; genera FAILED tras un 200. Corregir la redacción (relacionado con P1-01).
- **P3-12** En una base nueva, con el conjunto degradado, `createIndexes` (Pixels `r3_pixel_coordinate` y Chat `auto-index-creation`) espera al `commitQuorum` de los miembros votantes. Preparar ambos servicios **antes** de degradar el conjunto en C y D.
- **P3-13** `pixels-module/` no tiene `.dockerignore` y el contexto de `Dockerfile.r3` incluye `pixel-frontend`. Si aparece un `target/` o `node_modules/` local, el build se ralentiza.

**Conteo:** P0 = 0 · P1 = 1 · P2 = 8 · P3 = 13.

---

## 11. Correcciones mínimas necesarias antes de las pruebas definitivas

| ID | Corrección | Ámbito | Bloquea |
|---|---|---|---|
| C1 | Admisión consciente del presupuesto (P1-01), **o** un ADR explícito que acepte FAILED por encima de la rodilla y retire `failed_total=0` del criterio | `db.rs`/`worker.rs`, pocas líneas | D, k6 |
| C2 | Exponer contadores y `oldest_pending_age_ms`; separar `obsolete` (P2-07) | `routes.rs`/`worker.rs` | RTO/RPO de Pixels |
| C3 | Modo de topología R3 en S3 sin relajar el modo P3 (P2-03) | `security-tests/` | Regresión S1–S5 |
| C4 | Overlay de control A con la misma imagen, caché y límites (P2-06) | Compose | Comparación A/B/C/D |
| C5 | Limitar `block_permanently` y exponer el estado en health (P2-01) | `db.rs`/`worker.rs` | T10 |
| C6 | Procedimiento de experimentos sin `compose up` con dependencias (P2-05) | README y verificador | C, D |
| C7 | (Opcional por decisión del equipo) `ReadConcern.MAJORITY` en la búsqueda de idempotencia de Chat, o regla equivalente en el verificador (P2-04) | Java o verificador | RPO de Chat |

---

## 12. Riesgos para las pruebas de rendimiento

- **Cuello de botella primario probable:** el worker secuencial con `majority+journal` (Utilization Law con un solo servidor: X_max = 1/D_write). Hay que medir D_write en A frente a B.
- **Cola:** por la Ley de Little, `pendientes ≈ λ·W`. Si W se acerca a 20 s, aparecen FAILED (P1-01).
- **Cooldown:** limita λ ≤ VUs/5 s. La rodilla del sistema queda en una relación fija con el número de VUs; no confundirla con la saturación del servidor.
- **Mutex de admisión:** riesgo bajo; medirlo con un perfil de CPU si la latencia de `place` crece sin que crezca la cola.
- **Driver MongoDB:** tamaño del pool irrelevante con un solo escritor. Las lecturas `majority` del snapshot solo se hacen al arrancar.
- **CPU y RAM en la VM de 8 GB:** 3 `mongod` (0,5 GB de caché cada uno más la sobrecarga, ≈ 2,5–3 GB), la JVM de Chat, 4 PostgreSQL, RabbitMQ, Nginx y el propio k6. **Ejecutar k6 fuera de la VM o fijarlo a CPUs dedicadas**, y fijar límites (`cpus`, `mem_limit`) iguales en todas las condiciones.
- **Disco dinámico de 80 GB:** la latencia de `fsync` es variable. Hacer el calentamiento separado y considerar preasignar.
- **Rate limiting y gateway:** comprobar que el límite del proxy no se convierta en la rodilla medida.
- **k6 por WS:** no observa rechazos; usar los contadores del servidor (C2).
- **Generador de carga:** registrar su CPU; descartar repeticiones con el generador saturado.

---

## 13. Criterios de aceptación de R3

1. Bootstrap limpio e idempotente en **Ubuntu 24.04** (repetición con 0 y misma identidad), con el guard probado.
2. `rs.conf()`: 3 votantes con datos, `electionTimeoutMillis=3000` y el Write Concern por defecto `majority`.
3. **RTO** (T0→T2 en Chat y T0→T3 en Pixels) ≤ 10 s con SIGKILL, en 3 repeticiones por condición. Se reporta aparte T0→T1 (elección), **que no es el RTO**.
4. **RPO = 0** confirmadas: cada 201 de Chat y cada 200 tras lectura `majority` aparecen después de la reintegración; para Pixels, `D ≥ C` y `D ≤ C+U` sobre coordenadas únicas.
5. 0 duplicados de `client_message_id`.
6. Sin escrituras sin quórum: con 2 nodos caídos, ningún CONFIRMED ni 201.
7. Reintegración a SECONDARY sin intervención y sin una segunda elección espuria.
8. `chat-api` y `pixels-api` sin reinicios (`RestartCount` y `StartedAt` constantes).
9. S1–S5 originales en OK, la S3 en modo R3 en OK y `r3_mongo_cluster.py` completo en OK.
10. `failed_total = 0` en D por debajo de la rodilla (o el criterio que fije el ADR de C1).
11. P2 conservado: 50 ms, lote de 100, flush de 2 s y cooldown de 5 s, con el 503 documentado.

---

## 14. Recomendaciones para Prompt 07 (verificador automatizado R3)

**Condiciones experimentales:**
- **A0:** P4 original (`c1557b8`), standalone, código y `Dockerfile` originales. Es la referencia histórica, **no** un control.
- **A:** misma imagen que B (`Dockerfile.r3`), **Replica Set de un miembro** (`rs0` con 1 votante), con el mismo keyfile, la misma caché (0,5 GB) y los mismos límites. Justificación: con un standalone, el driver desactiva los retryable writes, no hay escrituras en el oplog y `majority` no usa la maquinaria de réplica. La diferencia A/B dejaría de deberse solo al número de réplicas. Un standalone con la misma imagen puede ejecutarse como **A′** opcional, para separar el efecto de la topología del efecto del software.
- **B:** PSS sano. **C:** PSS con 1 SECONDARY detenido (`docker kill` del contenedor, sin `compose up`). **D:** SIGKILL del PRIMARY bajo carga.
- Mismo conjunto de datos inicial (p. ej., 40 000 píxeles sembrados) y el mismo `.env` de proceso en todas las condiciones.

**Casos de Chat que faltan:**
1. POST continuo (20/s) con un `client_message_id` único por mensaje; SIGKILL del PRIMARY; registrar el estado, el `detail` (para distinguir el 503 de MongoDB, "El almacenamiento de Chat no responde", del 503 del PDP o CB) y la latencia de cada petición.
2. Reintento con el mismo id tras un 503 o timeout: 200 con el mismo cuerpo y un solo documento en `majority`.
3. Reintentos concurrentes con el mismo id durante la elección (P2-04).
4. Pérdida de quórum durante 30 s: 503 sin ningún 201, y recuperación.
5. PDP caído y MongoDB sano frente a PDP sano y MongoDB caído: los estados del CB (R4) son independientes.
6. Variante silenciosa (`docker pause` del PRIMARY), para medir el efecto de `readTimeout 5 s` frente a un fallo con RST.

**Verificador:** usar contenedores identificados por la etiqueta del proyecto sandbox; no usar `compose up` con dependencias tras T0; antes del kill, registrar la política de reinicio y verificar empíricamente si `docker kill` provoca un reinicio automático con `unless-stopped` (si lo hace, la duración de la caída no estará bajo control); y no ejecutar pruebas de caída mientras otro agente use el sandbox.

---

## 15. Medición del escenario formal (RTO ≤ 10 s, RPO = 0)

| Marca | Definición operativa | Fuente |
|---|---|---|
| **T0** | Instante efectivo de la pérdida: `docker kill --signal KILL` del PRIMARY, tomado del evento `die` de `docker events` | Docker |
| **T1** | Primera observación de `hello.isWritablePrimary=true` en un superviviente (sondeo cada 100 ms) y `electionDate` | mongosh en `net-mongo` |
| **T2** | Primer 201 de Chat para una petición **enviada después de T0**, verificada después con `majority` | Cliente y MongoDB |
| **T3** | Primera coordenada única de Pixels, admitida después de T0, observada con `majority` (sondeo ≤ 200 ms). T3b: momento en que `pendientes` vuelve al régimen estable | MongoDB y C2 |
| **T4** | El miembro muerto aparece como SECONDARY con un retraso de `optime` < 1 s | `replSetGetStatus` |

- **RTO_chat = T2−T0; RTO_pixels = T3−T0.** También se reportan T1−T0 y T3b−T0. **No se usa `electionTimeoutMillis` como RTO ni un 200 de `/health`.**
- **SIGKILL** frente a la **detención controlada** del smoke: la segunda permite un stepdown y no representa una caída abrupta.
- **Casos:** sin carga; bajo carga (en o por debajo de la rodilla); escrituras antes del fallo (confirmadas antes de T0 → deben seguir presentes), durante el fallo (en vuelo en T0 → CONFIRMED, FAILED o UNKNOWN, ninguna confirmada perdida) y después (≥ T1); pérdida de quórum (2 nodos durante 30 s → 0 confirmaciones falsas); reintegración (T4 sin una segunda elección); APIs sin reinicios.
- **RPO de Pixels:** reservar una región de coordenadas por repetición (40 000 coordenadas en total; a ≤ 400/s caben más de 60 s por región si se reinicia entre repeticiones). Con `C` = `confirmed` del intervalo, `U` = `unknown` y `D` = coordenadas de la región con `author` o marca de la ventana en `majority`, se exige **D ≥ C** (ninguna confirmada perdida) y **D ≤ C + U**.
- **RPO de Chat:** el conjunto de 201 (más los 200 verificados) es un subconjunto de los documentos en `majority` tras T4.
- **Dominio de fallo:** las tres réplicas comparten host. El resultado demuestra la tolerancia a la caída de un proceso, no a la del host.

---

## 16. Portabilidad (Ubuntu Server 24.04, 4 vCPU, ~8 GB, disco dinámico de 80 GB)

| Elemento | Estado | Acción |
|---|---|---|
| Scripts Bash y LF | `.gitattributes` fuerza LF en `mongo/**` y `*.sh`; el árbol de trabajo ya usa LF | Comprobar tras un `git clone` en Ubuntu |
| Permisos | Los scripts se invocan con `bash` y el keyfile se genera dentro del contenedor (`999:999 0400`) | Sin dependencias del host |
| Rutas | Relativas a la raíz del proyecto | OK |
| Docker Compose | Ubuntu tendrá probablemente un plugin ≥ 2.2.3. Repetir `compose-model.py` con la versión real | Validar |
| `Cargo.lock` | Solo `Dockerfile.r3` lo usa (`--locked`) | P2-06 |
| Builds reproducibles | Imágenes flotantes | P3-05 |
| Memoria y CPU | Sin límites | §12 |
| TLS | No cambia | Regresión S1 |
| Pools de redes Docker | En Desktop se agotaron los pools IPv4 con tres proyectos (`R3-DISENO.md` §17) | En Ubuntu, limpiar los proyectos antiguos solo con autorización, o ampliar `default-address-pools` |

---

## 17. Veredicto

| Dimensión | Resultado |
|---|---|
| INFRAESTRUCTURA R3 | **APROBADA** (con las observaciones operativas P2-05 y P3-07) |
| PERSISTENCIA PIXELS | **OBSERVADA** (P1-01, P2-01) |
| CONCURRENCIA | **APROBADA** |
| DURABILIDAD | **OBSERVADA** (P1-01, P2-04) |
| P2 PRESERVADO | **SI** (mecanismos y parámetros intactos; el 503 es un cambio observable documentado) |
| HALLAZGOS P0 | **0** |
| HALLAZGOS P1 | **1** |
| HALLAZGOS P2 | **8** |
| HALLAZGOS P3 | **13** |
| REQUIERE CORRECCIONES ANTES DE PRUEBAS | **SI** (C1–C6 antes de las mediciones definitivas) |
| LISTO PARA PROMPT 07 | **SI**, siempre que Prompt 07 aplique C1–C6 antes de cualquier medición definitiva |


## Adenda de seguimiento R3

Registro posterior al informe de Claude. Consultar la [matriz C1–C7 y criterios pendientes](R3-REMEDIACION.md) y el [informe de ejecución autónoma](R3-AUTONOMOUS-EXECUTION-REPORT.md).
