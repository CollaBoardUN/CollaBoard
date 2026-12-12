# R3 — Cluster Pattern · Diseño e implementación de infraestructura

- **Responsable:** Marlon David Pabón Muñoz · Equipo 1e · CollaBoard P4.
- **Base integrada:** `c1557b80b43a3092bb347a975adeed18074e8212`. R3 se integra con el trabajo existente de P1, P2, R1, R2, R4 e I1.
- **Entorno definitivo:** repositorio original, rama `feat/p4-Marlon-tarea`.
- **Prompt 04:** infraestructura y configuración de R3. **Prompt 05:** recuperación y persistencia de Pixels e integración de las APIs.
- **Topología adoptada por el responsable de R3:** PSS. El reparto original (Paquete 6) describe PSA con árbitro. No se registra una aprobación formal del equipo.

---

## 0. Hallazgos de código que condicionan el diseño (verificados en la base)

| # | Ubicación | Hallazgo | Impacto en R3 |
|---|---|---|---|
| H1 | `pixels-module/pixel-backend/src/db.rs` `MongoPersistence::new` | Si el `ping` inicial falla, `db = None` para siempre: modo memoria permanente; `flush_batch` hace `batch.clear()` y descarta todo. | Un arranque durante una elección deja Pixels sin persistencia hasta reiniciar el contenedor. |
| H2 | `db.rs` `connected` | Solo se escribe `true` una vez; nunca vuelve a `false`. `/api/health.database_connected` no refleja el estado real. | No hay observabilidad del failover desde Pixels. |
| H3 | `db.rs` `flush_batch` | `update_one` secuencial por registro; el error se registra y **el registro se pierde**. Sin Write Concern explícito (usa el de la URI; hoy ninguno → `w:1`). | Durante el failover se pierden escrituras aceptadas; además, "éxito" hoy significa `w:1`, no mayoría. |
| H4 | `db.rs` | `server_selection_timeout = 3 s` fijo en código. Durante una elección cada `update_one` puede bloquear ~3 s; un lote de 100 puede bloquear el worker ~300 s. | El worker deja de vaciar el canal y este se llena. |
| H5 | `state.rs:135` | `let _ = self.persistence_tx.try_send(record);` se ignora `Full`. | Pérdida silenciosa cuando el canal de 10 000 se llena (consecuencia directa de H4). |
| H6 | `main.rs` | `load_initial_state` solo se ejecuta al arrancar; si falla, el canvas queda vacío y nunca se recarga. | Tras recuperarse, el canvas en RAM no coincide con la BD. |
| H7 | `config.rs` | `PIXELS_MONGO_URI` tiene prioridad sobre `MONGODB_URL`. | Se puede inyectar la URI multi-host desde el override **sin tocar** `docker-compose.yml`. |
| H8 | `chat-module/.../MongoConfiguration.java` | `WriteConcern.MAJORITY.withJournal(true).withWTimeout(5 s)`, `serverSelectionTimeout 5 s`, `connectTimeout 3 s`, `readTimeout 5 s`. Inserción de un solo documento (mensaje + evento outbox); índice único `{boardId, senderId, clientMessageId}`; `DuplicateKeyException` → devuelve el previo. | Chat ya está preparado; solo necesita la URI multi-host. |
| H9 | `security-tests/s3_segmentacion.py:173` | `net-mongo` espera exactamente `{chat-api, pixels-api, pixels-nosqldb}` y compara por igualdad. | Con R3 levantado, S3 dará FAIL ("sobran mongo-node-2, mongo-node-3"). |
| H10 | `docker-compose.yml` | No hay límites de CPU/memoria en ningún servicio. Las anclas `x-restart` / `x-logging` son YAML local: **no se heredan entre archivos**. | En la VM de 8 GB, tres `mongod` con la caché WiredTiger por defecto (50 % de (RAM−1 GB) **cada uno**) pueden provocar OOM. El override debe repetir `restart` y `logging`. |
| H11 | `notifications-module/compose.gateway.yml` | No referencia MongoDB. | Sin conflicto con el override R3. |
| H12 | `mongo/init/10-create-databases.sh` | Crea los usuarios `pixels` y `chat` (rol `readWrite` sobre su propia BD) solo con el volumen vacío. Finales LF garantizados por `.gitattributes`. | Reservado a standalone. El override cubre el directorio heredado. |

Supuesto explícito: **`pixels-api` corre con una sola instancia** (el canvas vive en la RAM del proceso). Si R2 llegara a escalarlo, el orden por coordenada entre réplicas ya no estaría garantizado; ese problema es anterior a R3 y queda fuera de su alcance.

---

## 1. Topología (Tarea 1)

### 1.1 Comparación

| Criterio | A. Standalone (actual) | B. PSA (Primary-Secondary-Arbiter) | C. PSS (Primary-Secondary-Secondary) |
|---|---|---|---|
| Nodos con datos | 1 | 2 | 3 |
| Tolera la caída de 1 miembro | No: SPOF | Mantiene un primario, pero ver la fila siguiente | **Sí** |
| `w:majority` con un nodo de datos caído | — | **No se cumple**: queda un solo nodo de datos, los `insert` de Chat terminan en `wtimeout` 5 s y el *commit point* se detiene (presión de caché, crecimiento del historial) | **Sí**: 2 de 2 nodos de datos vivos confirman |
| RPO de escrituras confirmadas tras perder el primario | Depende del disco local | 0 si la escritura fue confirmada por mayoría | 0 si la escritura fue confirmada por mayoría |
| Resincronización tras reintegrarse | — | Una sola fuente | Dos fuentes posibles |
| Coste (RAM/disco/CPU) | 1× | ~2× (el árbitro es ligero) | ~3× (mitigado: el dataset pesa MB) |
| Complejidad del bootstrap | Ninguna | Media (además requiere `setDefaultRWConcern` para el árbitro) | Media |
| Recomendación de MongoDB | Solo desarrollo | Desaconsejada con `w:majority` | Topología de referencia |

**Decisión del responsable de R3: C (PSS).** Chat ya exige `w:majority` (H8) y Pixels lo adoptará. Con PSA, la caída del único secundario con datos convierte "un fallo tolerado" en "escrituras indisponibles hasta 5 s y luego errores": justo lo que R3 debe evitar. PSS es la única de las tres opciones que mantiene escrituras **confirmadas por mayoría** con cualquier miembro caído. El coste extra es un `mongod` más, aceptable porque los datos ocupan unos pocos MB y porque se limita la caché (sección 2.4).

> El reparto registró PSA. R3 usa tres miembros con datos para preservar el quorum de escritura con un fallo.

### 1.2 Parámetros fijados

| Parámetro | Valor | Nota |
|---|---|---|
| Imagen | `mongo:7` | La misma de la base; no se añade ninguna imagen nueva |
| Replica Set | `rs0` | |
| Miembros | `pixels-nosqldb:27017` (`_id 0`), `mongo-node-2:27017` (`_id 1`), `mongo-node-3:27017` (`_id 2`) | Todos votan (`votes:1`) |
| Prioridades | **1 / 1 / 1** | Iguales a propósito: si el nodo 1 tuviera mayor prioridad, al reintegrarse forzaría una **segunda** elección (y una segunda ventana de indisponibilidad). |
| `settings.electionTimeoutMillis` | 3000 | Por defecto son 10000 |
| `settings.heartbeatIntervalMillis` | 2000 (por defecto) | Configuración predeterminada comprobada en bootstrap |
| Red | `net-mongo` (`internal: true`), sin `ports:` | |
| Volúmenes | `pixels_mongo_data` (existente), `mongo_r3_node2_data` y `mongo_r3_node3_data` (nuevos), `mongo_r3_keyfile` y `mongo_r3_state` (nuevos) | Independientes |
| Autenticación interna | `--keyFile` (SCRAM entre miembros) | Generado en un volumen, nunca en el repositorio |
| Credenciales | root solo en el nodo 1 y en `mongo-rs-init`; `pixels` → `readWrite@collaboard_pixels`; `chat` → `readWrite@chat` | Se replican automáticamente con `admin.system.users` |
| Write Concern | `w:majority, j:true, wtimeout 5000 ms` | Mayoría y journal en ambas URI. Chat conserva su límite de 5 s en código (H8) |
| `retryWrites` | `true` | En las URIs de ambos servicios |

---

## 2. Infraestructura (Tarea 2)

### 2.1 Override y orden de arranque

Los tres archivos Compose y el perfil `pixels-ui` conservan los 17 servicios originales activos. R3 añade `mongo-node-2`, `mongo-node-3` y dos trabajos de inicialización. La [guía operativa](../../mongo/r3/README.md) contiene comandos para Bash y PowerShell.

| Servicio | Papel en R3 |
|---|---|
| `mongo-keyfile-init` | Sin red. Comprueba la procedencia de los tres volúmenes y prepara o valida el keyfile persistente. |
| `pixels-nosqldb` | Semilla. En un volumen nuevo, el entrypoint oficial crea solo root en un proceso temporal de loopback. Un tmpfs cubre los scripts standalone heredados. |
| `mongo-node-2` y `mongo-node-3` | Miembros con keyfile y almacenamiento propio. Reciben sus usuarios por replicación. |
| `mongo-rs-init` | Espera el modo réplica y el ping de los tres procesos. Se autentica, inicia un conjunto nuevo o verifica el existente y comprueba los usuarios. |
| `chat-api` y `pixels-api` | Esperan la salida 0 de `mongo-rs-init` y conservan la dependencia de salud de la semilla. Las elecciones posteriores las manejan los drivers. |

El único ajuste del Compose base está en el healthcheck de `pixels-nosqldb`. Compose 2.2.3 concatena las listas heredadas. La semilla invoca la sonda R3 si está montada y ejecuta el ping previo cuando corre standalone.

### 2.2 Estados de volumen

- **A. Nuevos:** registra una generación por conjunto, genera el keyfile y crea y verifica `rs0`.
- **B. R3 existente:** comprueba marcadores, identidad, topología y autenticación. Conserva usuarios y contraseñas.
- **C. Standalone existente:** aborta antes de arrancar MongoDB sobre datos sin identidad R3. La migración usa respaldo, restauración y validación.
- **D. Mezcla o incompatibilidad:** aborta ante claves alteradas, marcas de otra generación, miembros incorrectos o identidad incompatible. Conserva todos los volúmenes.

### 2.3 Rollback

Pausar escrituras y respaldar `chat` y `collaboard_pixels` desde el PRIMARY. Restaurar en un standalone limpio de un proyecto separado. Comprobar datos, índices y accesos antes del corte. Conservar la fuente y los volúmenes R3. Ver [respaldo, restauración y rollback](../../mongo/r3/README.md#migración-y-rollback-mediante-respaldo-lógico).

### 2.4 Recursos en la VM (4 vCPU, 8 GB)

- Sin límite, WiredTiger reserva por defecto `0,5 × (RAM − 1 GB)` ≈ 3,5 GB **por `mongod`**, y cada contenedor cree tener la VM entera para sí. Con tres nodos más los 17 servicios existentes, el riesgo de OOM es real. Esto no es "reducir recursos arbitrariamente": esa fórmula supone un `mongod` por host.
- **Configuración inicial**. `--wiredTigerCacheSizeGB 0.5` por nodo, ajustable con `R3_WT_CACHE_GB`. Limita únicamente la caché interna. El mismo presupuesto por nodo se aplica a A0 y A, y se registra el consumo total con `docker stats`.
- `--oplogSize 1024` por nodo, para que el uso de disco sea predecible (el valor por defecto es el 5 % del disco libre).
- Para las comparaciones, R3 aplica a cada `mongod` el mismo límite inicial de 1 CPU y 1 GiB mediante `R3_MONGO_CPUS` y `R3_MONGO_MEMORY_BYTES`. Documentar el conjunto de parámetros antes de fijar la primera serie de mediciones.

---

## 3. Chat (Tarea 3)

URI del override.

```
MONGODB_URI=mongodb://${CHAT_MONGO_USER}:${CHAT_MONGO_PASSWORD}@pixels-nosqldb:27017,mongo-node-2:27017,mongo-node-3:27017/chat?authSource=chat&replicaSet=rs0&retryWrites=true&w=majority&journal=true
```

- `MongoConfiguration.java` **se conserva intacto**. Spring aplica primero la URI y después el *customizer*, así que `MAJORITY + j + wtimeout 5 s` sigue mandando; los parámetros de la URI son redundantes y documentan la intención.
- No se tocan `CollaborationClient`, el Circuit Breaker (R4), RBAC, el contrato `client_message_id` (SNAKE_CASE) ni el índice de idempotencia.
- **Timeouts sin cambios.** Estimación teórica (NOT RUN): unos 3 s para detectar la caída y elegir, menos de 1 s para la elección y redescubrimiento inmediato del driver ante el error de red. `retryWrites` reintenta **una vez** la inserción tras elegir un servidor nuevo dentro de `serverSelectionTimeout = 5 s`. Se espera RTO ≈ 4–7 s, por debajo del objetivo de 10 s. Un timeout solo se cambiará si C4 mide RTO > 10 s.
- Semántica ante resultados ambiguos: si llega un `wtimeout` o un error de red tras enviar la operación, el cliente recibe un error y reintenta con el mismo `client_message_id`. Si la escritura sobrevivió, el índice único devuelve el mensaje existente; si se revirtió (*rollback*), se inserta de nuevo. Sin duplicados.
- La remediación C7 aplica `ReadConcern.MAJORITY` en las dos búsquedas de duplicados de `ChatService`. Un reintento idempotente devuelve el mensaje original después de que sea visible por mayoría. El cambio se limita a estas consultas.

---

## 4. Pixels · persistencia resiliente

Prompt 04 configuró `PIXELS_MONGO_URI` y `MONGODB_URL` con tres hosts, `authSource=collaboard_pixels`, `replicaSet=rs0`, `retryWrites=true`, `w=majority` y `journal=true`. `PIXELS_MONGO_URI` conserva la precedencia. Prompt 05 mantiene un único cliente Rust mientras la URI sea válida. Usa el driver fijado en el lockfile del workspace (MongoDB Rust Driver 3.9.1), lee snapshots y reconciliaciones con mayoría y confirma escrituras con mayoría y journal. El driver vuelve a seleccionar el primario. Sus reintentos internos de operaciones elegibles ocurren dentro del plazo de cada llamada de la aplicación. [Manejo de errores del driver](https://www.mongodb.com/docs/drivers/rust/current/op-error-handling/)

### Admisión y orden

Un FIFO conserva un registro individual por evento. La ventana de persistencia reúne hasta 100 registros y dispara flush cada 2 s. Una misma reserva cubre el evento desde la admisión hasta su salida terminal, incluidos los eventos que ya retiró el worker. El límite compartido es de 10 000 eventos, más un presupuesto de 16 MiB de identificadores de usuario contenidos en esos registros. Las estructuras fijas se acotan por el número de eventos. Cada reserva coordina la mutación del canvas, el orden de publicación WS y la inserción en el FIFO sin esperar MongoDB bajo el lock de admisión.

Si la cola o el presupuesto se agotan, la operación pendiente más antigua alcanza 16 s, el worker cerró o la configuración MongoDB es inválida, REST responde `503` con el objeto `ERROR` existente. El rechazo ocurre antes de tocar canvas, cooldown, métricas de colocación, actividad o WS. La colocación admitida sigue devolviendo `200` y la respuesta de la API conserva sus campos. El cooldown de 5 s conserva `429`. WebSocket conserva su protocolo y registra internamente los rechazos con el mecanismo existente.

### Reintento, reconciliación y apagado

- El tiempo de selección y el de conexión son de 2 s. MongoDB tiene `wtimeout=2 s`, y cada llamada de escritura y reconciliación tiene un plazo conjunto de hasta 2,5 s. Los cinco intentos y 20 s de cada evento comienzan en el primer intento real de escritura. La espera en cola y en preparación de MongoDB queda fuera de este plazo. La preparación inicial tiene un plazo de 4 s por intento, con espera entre reintentos. Durante una indisponibilidad prolongada, la edad de la cola activa backpressure y las reservas existentes permanecen acotadas.
- Se reintenta la cabecera del lote ante errores transitorios. El backoff global de un único worker pasa por 150, 300, 600, 1 200 ms y se limita a 2 s. Durante una caída compartida, los otros registros esperan su turno sin provocar una ráfaga de llamadas a un servidor caído. Auth y opciones inválidas bloquean la admisión y dejan constancia de un fallo permanente. La salud de conexión registra observaciones de selección, escritura y sondas del primario. Liveness continúa en HTTP 200.
- MongoDB asigna una época creciente por arranque mediante un contador de mayoría en `r3_persistence`. El proceso da una secuencia a cada admisión, en orden FIFO. Un índice único por `x,y` y una actualización condicional por `(r3Epoch,r3Sequence)` impiden que un envío atrasado pise una versión nueva. Los documentos existentes sin versión son válidos. Un no-op exige comprobar la marca exacta con lectura de mayoría. Si la lectura encuentra una versión superior, registra la operación obsoleta como `UNKNOWN` y libera su reserva. El diseño usa la única instancia de Pixels del despliegue actual.
- Al reconectar durante el arranque, el worker lee un snapshot completo de mayoría, sin aplicar resultados parciales, y lo fusiona con las coordenadas que el proceso aún no ha tocado. Las colocaciones aceptadas mientras MongoDB estaba caído conservan su color en RAM y se escriben en orden. La carga del snapshot solo modifica RAM.
- SIGTERM o Ctrl+C cierran la admisión y permiten hasta 7 s de drenaje. Si vence el plazo, los eventos nunca enviados se contabilizan como fallidos y los que pudieron llegar a MongoDB como desconocidos. Un kill abrupto del proceso puede perder la cola en RAM.

| Estado | Significado |
|---|---|
| ACCEPTED | Reserva obtenida y evento encolado. Puede haber HTTP 200, cambio en RAM y difusión WS en este punto. |
| PENDING | Evento en cola, en lote o retenido en reintento. Mantiene su reserva. |
| CONFIRMED | Escritura con mayoría y journal o reconciliación exacta mediante mayoría. |
| FAILED | Rechazo definitivo, expiración o agotamiento sin resultado ambiguo. |
| UNKNOWN | No se resolvió si la escritura llegó a aplicarse. Se contabiliza por separado y queda fuera de las escrituras confirmadas. |

El resumen de persistencia y el endpoint `/internal/r3/persistence` registran profundidad, edad de la operación pendiente más antigua, primer intento, reintentos, resultados, duración de flush y recuperación. El endpoint acepta conexiones loopback del contenedor. `expired_before_first_attempt=0` refleja que la política excluye ese tipo de expiración. Los mensajes muestran categorías sin URI ni credenciales. El JSON de salud conserva `databaseConnected` e incorpora `persistenceState`. La conectividad observada y el estado de preparación se exponen de forma separada de las confirmaciones.

El lote de hasta 100 conserva las escrituras individuales secuenciales. `Client::bulk_write` de Rust 3.9.1 requiere MongoDB 8.0. El comando `update` múltiple de MongoDB 7 exigiría ampliar la reconciliación por operación y recuperar el comportamiento de reintentos del driver. El costo de la decisión actual es un viaje de red por escritura más las lecturas de reconciliación. [MongoDB Rust Driver, operaciones bulk](https://www.mongodb.com/docs/drivers/rust/current/crud/bulk/)

### Integración con lo existente

El Write-Behind, batching y Event Coalescing conservan su atribución a P2. R3 mantiene la ventana WS de 50 ms con el mismo difusor, conserva el cooldown y no combina escrituras por coordenada. R2 conserva las rutas y liveness de Pixels. Chat conserva los contratos, el índice de idempotencia, el outbox y los mecanismos de R4.

---

## 5. Seguridad

El complemento [r3_mongo_cluster.py](../../security-tests/r3_mongo_cluster.py) comprueba membresía de `net-mongo`, red interna, ausencia de puertos publicados, UID/GID del proceso y keyfile de solo lectura en modo `0400`. En el stack completo prueba TCP desde cada servicio activo y verifica autenticación y prohibición de lectura y escritura cruzadas desde Chat y Pixels. `mongo-rs-init` ocupa temporalmente `net-mongo` y debe finalizar antes de medir la membresía estable.

El modo histórico de S3 conserva su expectativa exacta de tres servicios. `s3_segmentacion.py --topologia r3` exige las dos APIs y los tres nodos, incorpora los destinos adicionales a la matriz y sondea su egreso. Ejecutar la suite S1–S5 sobre el fixture integrado de Ubuntu según el [procedimiento de despliegue](R3-UBUNTU-DEPLOYMENT.md).

---

## 6. Justificación arquitectónica (Tarea 6)

### 6.1 Tácticas (Bass, Clements, Kazman, *Software Architecture in Practice*)

| Táctica | Categoría | Realización en R3 | ¿Nueva en R3? |
|---|---|---|---|
| **Heartbeat** | Detect Faults | Latido entre miembros de `rs0` cada 2 s; monitores SDAM de los drivers Java y Rust | **Nueva** (los healthchecks de Docker y las Health Probes de R2 ya existían: autores originales y Stephan) |
| **Voting** | Detect Faults / Recover | Elección por mayoría de votos 2/3 (protocolo Raft de MongoDB); `w:majority` como quórum de escritura | **Nueva** |
| **Active Redundancy** | Recover | 3 nodos con datos; los secundarios aplican el oplog de forma continua. `w:majority` requiere al primario y al menos a un secundario votante. *Matiz honesto:* Bass define *hot spare* como réplicas que procesan las mismas entradas en paralelo; aquí replican el oplog del primario. Se clasifica como redundancia activa porque las réplicas están siempre al día y toman el control automáticamente, sin arranque ni restauración. | **Nueva** (distinta del Hot/Warm Spare PostgreSQL de R1, de Cristian) |
| **State (Re)Synchronization** | Recover / Reintroduction | *Initial sync* de los nodos nuevos; *catch-up* por oplog y *rollback* de escrituras sin mayoría al reintegrarse | **Nueva** |
| **Retry** | Recover | `retryWrites=true` (driver, 1 reintento); backoff exponencial acotado en el Write-Behind de Pixels | **Nueva** en la capa de datos. El reintento idempotente de Chat con `client_message_id` ya existía (P3). El retry/timeout entre PEP y PDP es de R4 (David). |
| **Reconfiguration** | Recover | Reasignación automática del rol PRIMARY y redescubrimiento de la topología por los drivers (URI multi-host) | **Nueva** |
| **Bound Queue Sizes** | Performance / Control Resource Demand | El canal de 10 000 **ya existía**. R3 aplica un tope común a cola, lote y reintentos, y acota los bytes variables. | Parcial: extiende lo existente |
| **Reduce Computational Overhead** | Performance | El backoff compartido evita un timeout sucesivo por cada evento en una caída común. | El Event Coalescing WS sigue atribuido a P2 (Stephan). |
| *Transactions* (Prevent) | Prevent | Inserción atómica de un único documento (mensaje + outbox) en Chat | **Existía** (P3); R3 no añade transacciones multi-documento |

### 6.2 Trade-offs

| Atributo | Efecto de R3 |
|---|---|
| **Availability** | ↑ Desaparece el SPOF; las escrituras continúan con 1 miembro caído; RTO esperado < 10 s (a medir). Con 2 caídos no hay primario: escrituras indisponibles por diseño (CP). |
| **Reliability** | ↑ Objetivo de RPO cero para lo confirmado por mayoría. Los pendientes de Pixels siguen acotados en RAM y se reconcilian tras un fallo transitorio. |
| **Performance** | ↓ Latencia de escritura: `w:majority + j` añade un viaje de replicación. En Chat ya se pagaba un fsync; en Pixels sube la latencia del worker, pero **no la de `place`** (asíncrona). Picos durante el failover. Se cuantifica con C1 frente a C2. |
| **Consistency** | ↑ Se espera que las escrituras confirmadas sobrevivan a un fallo de un nodo. Persiste la ventana de *read-your-writes* en Chat con `readConcern local`. |
| **Security** | Neutral/↑: autenticación interna por keyfile; sin puertos; dos contenedores más en `net-mongo` (más superficie, mitigada por la verificación R3 y la extensión de S3). |
| **Resource Consumption** | ↓ +2 `mongod` (≈ +0,5–1 GB de RAM con caché de 0,5 GB), +2 oplogs de 1 GB, más tráfico interno de replicación. |
| **Modifiability** | ↑ Override aislado con corte y rollback por respaldo lógico. ↓ El bootstrap añade dos trabajos y estado persistente. |

---

## 7. Tabla formal R3 (escenario de seis partes)

| Parte | Contenido |
|---|---|
| **Fuente** | Fallo de infraestructura interno: caída del proceso o contenedor del nodo MongoDB que actúa como PRIMARY (simulada con `docker kill`), o partición de red que lo aísla de `net-mongo` |
| **Estímulo** | El PRIMARY de `rs0` deja de responder a los latidos mientras hay escrituras concurrentes de `chat-api` (mensajes) y `pixels-api` (píxeles) |
| **Artefacto** | Capa de persistencia NoSQL `rs0` (`pixels-nosqldb`, `mongo-node-2`, `mongo-node-3`) y sus clientes `chat-api` (Java) y `pixels-api` (Rust) |
| **Entorno** | Operación normal bajo carga (k6, niveles de VUs de 60 s cada uno), con 3 miembros sanos al inicio, en Ubuntu Server 24.04 con Docker Engine nativo |
| **Respuesta** | Los secundarios detectan la pérdida por heartbeat y eligen por votación un nuevo PRIMARY. Los drivers redescubren la topología y reintentan las escrituras. Pixels conserva lo pendiente y lo confirma tras la elección. Al volver, el nodo caído se reintegra como SECONDARY y se resincroniza sin intervención manual. |
| **Medida de la respuesta** | **RTO ≤ 10 s** (desde el `kill` hasta la primera escritura de aplicación confirmada por mayoría en Chat y en Pixels); **RPO = 0** escrituras confirmadas (201 de Chat / `confirmed_total` de Pixels) perdidas; 0 duplicados en Chat; `failed_total = 0` en Pixels con un solo fallo; reintegración a SECONDARY sin acción manual |

---

## 8. Bootstrap implementado

El guard vincula un marcador por miembro a una generación persistente, valida la huella del keyfile y exige archivos de almacenamiento cuando existe un `replicaSetId` registrado. OpenSSL genera la clave en Linux. Su dueño se obtiene de `mongo:7` y su modo es `0400`.

El healthcheck comprueba el modo réplica y `ping` incluso antes de `rs.initiate()`. La semilla crea al root en el arranque temporal oficial en loopback. Los procesos definitivos usan keyfile y deshabilitan el bypass de localhost. El bootstrap remoto se autentica y crea o verifica los usuarios con `readWrite` limitado a su base, exige un PRIMARY y dos SECONDARY y comprueba el mismo `replicaSetId` y configuración en los tres miembros. Un fallo bloquea el arranque inicial de las APIs.

Referencias oficiales: [entrypoint de MongoDB](https://github.com/docker-library/mongo/blob/master/docker-entrypoint.sh), [despliegue con keyfile](https://www.mongodb.com/docs/v7.0/tutorial/deploy-replica-set-with-keyfile-access-control/) y [excepción localhost](https://www.mongodb.com/docs/v7.0/core/localhost-exception/).

---

## 9. Diagrama conceptual

```mermaid
flowchart LR
  subgraph app["red app (internal)"]
    CHAT["chat-api (Java)<br/>WriteConcern MAJORITY+j<br/>retryWrites · URI multi-host"]
    PIX["pixels-api (Rust)<br/>RAM canvas · WS 50 ms (P2)<br/>Write-Behind existente · URI multi-host"]
  end
  subgraph mongo["net-mongo (internal, sin puertos publicados)"]
    N1[("pixels-nosqldb<br/>rs0 · prio 1")]
    N2[("mongo-node-2<br/>rs0 · prio 1")]
    N3[("mongo-node-3<br/>rs0 · prio 1")]
    INIT["mongo-rs-init<br/>(one-shot, idempotente)"]
  end
  KF["mongo-keyfile-init<br/>(network_mode: none)"] -. volumen mongo_r3_keyfile :ro .-> N1 & N2 & N3
  CHAT -- "w:majority · PRIMARY descubierto" --> mongo
  PIX -- "w:majority · PRIMARY descubierto" --> mongo
  N1 <-- "heartbeat 2 s · voto 2/3 · oplog" --> N2
  N1 <-- "heartbeat 2 s · voto 2/3 · oplog" --> N3
  N2 <-- heartbeat --> N3
  INIT -. rs.initiate / verificación .-> N1
```

Si cae el PRIMARY, los miembros detectan el fallo por heartbeat, votan y eligen por mayoría. Los drivers redescubren la topología y el miembro reintegrado sincroniza por oplog. El Write-Behind de Pixels retiene y reintenta la cabecera del FIFO dentro del presupuesto.

---

## 10. Archivos del Prompt 04

| Archivo | Propósito |
|---|---|
| `docker-compose.r3.yml` | Override, tres miembros, red, URI de aplicaciones y orden de arranque. |
| `mongo/r3/keyfile-init.sh` | Guard de volúmenes y clave persistente. |
| `mongo/r3/rs-init.sh` y `mongo/r3/rs-init.js` | Tiempo acotado, bootstrap, usuarios y smoke. |
| `mongo/r3/compose-model.py` | Validación estática sanitizada y smoke del modelo efectivo. |
| `mongo/r3/README.md` | Despliegue, pruebas, migración y rollback. |
| `security-tests/r3_mongo_cluster.py` | Verificación complementaria de la segmentación. |

Los cambios en Rust, el verificador de failover, la matriz k6 y el ADR formal quedan para fases posteriores.

---

## 11. Propuesta de ADR 0026

> **ADR 0026 — Cluster Pattern: MongoDB Replica Set `rs0` (PSS) para Chat y Pixels**
> - **Estado:** borrador de ADR. PSS implementado por el responsable de R3.
> - **Autor:** Marlon David Pabón Muñoz (R3 · P4)
> - **Relacionado:** ADR 0010 (bases y credenciales separadas), 0013 (segmentación S3), 0019 (Pixels WS fan-out), P2 Coalescing/Write-Behind (Stephan), 0023 (R4), 0024 (R2), 0025 (R1)
>
> **Contexto.** `pixels-nosqldb` es un `mongo:7` standalone: un SPOF para Chat y Pixels. Chat ya escribe con `w:majority`, pero sobre un único nodo. Pixels descarta escrituras fallidas, ignora la cola llena y puede quedar en modo memoria permanente (H1–H6).
>
> **Decisión.** (1) Replica Set `rs0` PSS de tres miembros con votos y prioridades iguales, `electionTimeoutMillis = 3000`, keyfile y sin puertos, desplegado como override `docker-compose.r3.yml` con bootstrap idempotente de un solo uso. (2) Chat: solo la URI multi-host. (3) Pixels: Write Concern de mayoría explícito, conservación del cliente, FIFO con límite compartido y control de antigüedad por época y secuencia, reintento con backoff, manejo de `try_send` y estados explícitos de persistencia.
>
> **Alternativas.** Standalone (rechazada: SPOF). PSA (rechazada: con un nodo de datos caído `w:majority` no se cumple). Sharding (fuera de escala). `send().await` en Pixels (rechazada: introduce latencia de MongoDB en la ruta caliente de P2).
>
> **Consecuencias.** + Disponibilidad ante 1 fallo, RPO = 0 confirmadas, failover automático. − ~3× recursos de MongoDB, mayor latencia de escritura confirmada, sin escrituras con 2 nodos caídos, RPO > 0 para datos de Pixels que solo estén en RAM si cae `pixels-api`.
>
> **Verificación.** `reliability-tests/r3_cluster_failover.py`, `security-tests/r3_mongo_cluster.py`, regresión S1–S5 y matriz k6 C0–C4 (sección 12).

---

## 12. Plan de pruebas y experimental (Tareas 7 y 8)

### 12.1 Pruebas funcionales de confiabilidad (`r3_cluster_failover.py`)

Python 3 (biblioteca estándar más la CLI de `docker`, el mismo estilo que `r2_*`/`r4_*`). La telemetría de MongoDB se obtiene con `docker exec <nodo> mongosh` y las credenciales se leen del `.env` sin imprimirlas. Para Chat se obtiene un JWT por el flujo de login existente. Pixels recibe `user_id` en el cuerpo: se usan N `user_id` sintéticos para respetar el cooldown de 5 s **sin tocar la autenticación**.

| ID | Prueba | Procedimiento | Criterio |
|---|---|---|---|
| T0 | Línea base standalone (A0) | Escritura continua. Detener solo el nodo asignado a A0 durante 30 s y restaurarlo. | Registrar estados de aplicación y diferencias entre eventos admitidos y confirmados. |
| T1 | Topología | `rs.status()`, `rs.conf()` | 3 miembros, 1 PRIMARY y 2 SECONDARY, 3 votos, `electionTimeoutMillis = 3000`, `rs0` |
| T2 | Elección automática | `docker kill` del PRIMARY; sondear `hello` en los supervivientes cada 100 ms | Nuevo PRIMARY; `t_elección` registrado |
| T3 | Recuperación de Chat | POST continuos (p. ej. 20/s) con `client_message_id` único; kill del PRIMARY | RTO_chat = tiempo del kill al primer 201 posterior ≤ 10 s; ningún 201 perdido (T6) |
| T4 | Recuperación durable de Pixels | `place` continuos en coordenadas únicas durante la caída del PRIMARY | Medir profundidad de `pending`, `failed` y RTO desde la caída hasta la primera confirmación de aplicación. |
| T5 | Pendientes durante el failover | Provocar la caída a mitad de un lote | Registrar las transiciones terminales y verificar con mayoría el color y la marca de los eventos confirmados. |
| T6 | RPO | Tras la reintegración: listar el historial de Chat y comparar con el conjunto de 201; comparar los píxeles confirmados con `find` en el nuevo PRIMARY | **0** confirmados perdidos; 0 duplicados de `client_message_id` |
| T7 | Reintegración | `docker start` del nodo muerto | Vuelve a SECONDARY sin intervención, el `optime` alcanza al primario y **no hay segunda elección** |
| T8 | Pérdida de quórum | Detener dos nodos durante 30 s y recuperar uno | Verificar cero confirmaciones falsas. Medir profundidad de cola, expiraciones explícitas y reanudación del procesamiento al recuperar la mayoría. |
| T9 | Degradado | Parar 1 SECONDARY | Escrituras de mayoría siguen OK (2/2); latencias registradas |
| T10 | Arranque durante una elección | Reiniciar `pixels-api` justo tras el kill del primario | No queda en modo memoria; `database_connected` vuelve a `true` y el canvas se carga |
| T11 | Bootstrap idempotente | Casos A a D de la sección 2.2 | A y B terminan con 0. C y D abortan y conservan los volúmenes. |
| T12 | Rollback | Respaldo lógico y restauración según sección 2.3 | El standalone restaurado conserva los datos confirmados verificados. |
| T13 | Regresión S1–S5 | Suite existente **sin `--bajar`**, más `r3_mongo_cluster.py` | Todo OK. Aplicar S3 original al baseline y el complemento de R3 al clúster |
| T14 | Pruebas Rust | `cargo test` | Verde |

Cada condición definitiva se repite tres veces. Registrar la mediana, el mínimo y el máximo del RTO de elección y del RTO de aplicación.

### 12.2 Matriz experimental de rendimiento

| Config | Descripción |
|---|---|
| **A0** | P4 original (`c1557b8`), standalone y código original de Pixels |
| **A** | Código resiliente con standalone o Replica Set de un miembro, conservando la política de durabilidad |
| **B** | Código resiliente y PSS sano |
| **C** | Código resiliente y PSS degradado con dos miembros |
| **D** | Código resiliente y failover en el segundo 20 de cada ventana de 60 s |

- Niveles de VUs: **10, 50, 100, 200** (ajustables tras un ensayo piloto, que se documentará). **60 s de medición por nivel**, precedidos de 15 s de calentamiento que no se miden.
- Mezcla de carga: Chat POST y GET de historial; Pixels `place` (user_ids rotativos) y WS conectados.
- Métricas de la fase definitiva: promedio, p50/p95/p99 y errores por endpoint, throughput, `pending` máximo, `confirmed`/`unknown`/`failed`, rechazos por capacidad, CPU y RAM por contenedor (`docker stats` cada 1 s), RTO y RPO en D.
- Reproducibilidad: 3 repeticiones por celda. Registrar SHA, `docker version`, kernel, `nproc`/`free -m` y hash del `.env` sin publicar su contenido. Usar un volumen experimental propio por configuración y conservar los anteriores. Guardar las salidas en `docs/p4/evidencia/R3/<config>/<vus>/`.
- Entorno definitivo: Ubuntu Server 24.04 LTS, 4 vCPU, ~8 GB, Docker Engine nativo; todos los scripts en Bash con LF. En Windows solo se valida la sintaxis y se hace una prueba de humo.

---

## 13. Riesgos de integración

| ID | Riesgo | Mitigación |
|---|---|---|
| RI1 | S3 falla con los nodos nuevos (H9) | Complemento R3 y prueba original en la topología base |
| RI2 | Cruce con las zonas que usa R1 (Cristian) | Override limitado a MongoDB y sus clientes |
| RI3 | Cambios en `db.rs`/`state.rs` chocan con trabajo de Stephan | Limitar Prompt 05 a recuperar persistencia y preservar P2 |
| RI4 | Las sondas de R2 leen `/api/health` | Preservar código de estado, campos y contratos |
| RI5 | OOM en la VM | `--wiredTigerCacheSizeGB` y medición con `docker stats` (sección 2.4) |
| RI6 | Permisos del keyfile en Windows | Volumen con nombre y `chown`/`chmod` en `keyfile-init` (R-B2) |
| RI7 | Bootstrap con volúmenes mixtos | Detección V4 y aborto sin borrado |
| RI8 | `--bajar` / `down -v` destruye datos | Prohibido en todos los procedimientos R3 |
| RI9 | Ventana de *read-your-writes* en Chat (`readConcern local`) | Caso pendiente de la prueba de idempotencia bajo carga |
| RI10 | Varias réplicas de `pixels-api` romperían el orden por coordenada | Supuesto de instancia única (ya era así antes de R3) |
| RI11 | `docker-compose.dev-ports.yml` publica puertos de MongoDB | No combinarlo en las pruebas R3; `r3_mongo_cluster.py` lo detecta |
| RI12 | El reparto describe PSA | Registrar PSS y su motivación técnica en R3 |

## 14. Límites y decisiones de despliegue

- Tres procesos en una sola VM permiten probar la caída de un proceso. La VM y el almacenamiento siguen siendo un dominio de fallo compartido.
- Con dos miembros indisponibles se pierde la mayoría. `w=majority` protege el criterio de confirmación.
- Chat conserva read concern y timeouts actuales. Se mantiene el riesgo de lectura local inmediata al deduplicar.
- El tamaño de caché se evaluará en Ubuntu con carga equivalente. Los objetivos de RTO/RPO requieren mediciones en las aplicaciones bajo carga.

## 15. Criterios de aceptación

1. `docker compose … -f docker-compose.r3.yml up` desde cero deja `rs0` con tres miembros sanos y la repetición verifica el conjunto existente. Un volumen standalone requiere migración.
2. RTO (aplicación) ≤ 10 s en tres repeticiones por condición definitiva, para Chat y para Pixels.
3. RPO = 0 escrituras confirmadas perdidas en todas las repeticiones (T6); 0 duplicados en Chat.
4. Pixels conserva `pending` ≤ 10 000, y contabiliza explícitamente rechazos, fallos por expiración y resultados ambiguos. La prueba de un fallo debe informar si hubo eventos terminales además de los confirmados.
5. Reintegración automática sin segunda elección (T7).
6. Pérdida de quórum: ningún éxito falso y recuperación completa al restablecerse (T8).
7. Seguridad: `r3_mongo_cluster.py` OK; ningún puerto de MongoDB publicado; S1–S5 sin regresiones y membresía según la topología.
8. El ajuste base sigue limitado al healthcheck MongoDB. Se conservan `.env.example`, la implementación Java de Chat, cooldown y ventana de 50 ms. Se documenta HTTP 503 para rechazos de admisión en Pixels y se preserva su respuesta de éxito.
9. Rollback demostrado sin pérdida de datos confirmados.
10. Evidencia real en `docs/p4/evidencia/R3/`, ADR 0026, fragmento y diagramas; ningún resultado inventado.

---

## 16. Experimentos pendientes

A0 usa la base P4 original y MongoDB standalone. A usa el código resiliente con un Replica Set de un miembro. B usa el PSS sano, C usa el mismo conjunto degradado con dos miembros y D provoca failover bajo carga. A, B, C y D conservan el mismo algoritmo de persistencia, versión de MongoDB y condiciones de recursos por nodo. La comparación A0/A incluye cambios en el software y en el modo de MongoDB. A/B permite examinar el efecto de pasar de uno a tres miembros de datos, con el mismo código y presupuesto por nodo. Ver el [runbook experimental](R3-EXPERIMENT-RUNBOOK.md).

La validación definitiva en Ubuntu tendrá calentamiento separado y tres repeticiones de 60 segundos por nivel de VUs. Medirá throughput, avg/P50/P95/P99, CPU y RAM, profundidad de cola, durabilidad, rodilla, leyes de Little y de utilización, y failover con RTO/RPO. Para verificar confirmaciones, usar identificadores trazables y coordenadas controladas que eviten confundir sobrescrituras legítimas con pérdidas.

## 17. Validación preliminar de Prompt 04

| Prueba | Resultado observado |
|---|---|
| Modelo efectivo con Compose 2.2.3 | PASS. 17 servicios originales y cuatro nuevos. Red interna, tres volúmenes de datos, dependencias de arranque y URI verificadas sin imprimir credenciales. |
| Arranque limpio e idempotencia en Docker Desktop | PASS. MongoDB 7.0.43. Arranque con cinco montajes nuevos, un PRIMARY y dos SECONDARY. Los inicializadores volvieron a salir con código 0 y la identidad se conservó. |
| Write Concern y seguridad de MongoDB | PASS en el smoke. Cada cuenta confirmó una escritura con mayoría y journal, y los tres miembros la devolvieron con lectura de mayoría. Las cuentas carecen de permisos cruzados y administrativos. Los miembros rechazan operaciones administrativas sin credenciales. Keyfile de solo lectura, UID/GID 999:999, modo 0400 y puertos sin publicar. |
| Guard ante volúmenes standalone y mezclados | PASS con fixtures de almacenamiento desechables en tmpfs. El guard rechazó ambos casos y preservó el keyfile existente. |
| Stack completo, prueba TCP desde las APIs y demás servicios, suite S1–S5 | NOT RUN. Docker Desktop agotó los pools IPv4 predeterminados al intentar crear todas las redes en un tercer proyecto. Se ejecutó el submodelo MongoDB en `p4r3cluster`. |
| Failover bajo carga, RTO/RPO de aplicación, k6, migración y rollback operativos | NOT RUN. |

Salidas originales: [arranque limpio e idempotencia](evidencia/R3/prompt04-arranque-limpio.txt), [recuperación del primer arranque y versión de la imagen](evidencia/R3/prompt04-mongodb.txt), [rechazos del guard](evidencia/R3/prompt04-guard.txt) y [validación estática](evidencia/R3/prompt04-estatico.txt).

## 18. Recuperación de sesión y resultados de Prompt 05

Tras la suspensión quedaron los cambios locales de Rust en `db.rs`, `db/worker.rs`, `state.rs`, `routes.rs` y `main.rs`. La compilación anterior quedó sin resultado y todavía no había pruebas ni evidencias de Prompt 05. Se continuó sobre esos archivos en `feat/p4-Marlon-tarea`. El sandbox conservó la identidad `6b1c310d54f3040d176946db`, el bootstrap completado, sus volúmenes y el keyfile con UID/GID 999:999 y modo 0400.

### Justificación por archivo

| Archivo | Cambio |
|---|---|
| `db.rs` | Cliente conservado, mayoría y journal, admisión acotada, carga de snapshot y actualización condicional por versión. |
| `db/worker.rs` | FIFO, retención y backoff, distinción de resultados terminales y drenaje acotado. |
| `state.rs`, `routes.rs` y `main.rs` | Admisión previa a RAM y WS, HTTP 503 con el cuerpo de error existente cuando la persistencia no admite la operación, y paso de SIGTERM al worker. |
| `docker-compose.r3.yml`, `Dockerfile.r3` y `compose-model.py` | Selección y verificación del build bloqueado de Pixels en R3. El Compose base conserva el ajuste de salud de Prompt 04. |
| `db/tests.rs` y `ChatR3IntegrationTest.java` | Pruebas de cola, orden, snapshot, idempotencia y lectura de mayoría. Chat ejecuta su código de producción existente. |
| `prompt05-smoke.py` y `r3_mongo_cluster.py` | Prueba aislada de API y conmutación. El complemento S3 reconoce servicios con etiqueta Compose y sigue comprobando la membresía real de la red. |

### Resultados observados

| Comprobación | Resultado |
|---|---|
| Rust y Compose | PASS en `cargo check --locked`, 13 pruebas Rust ordinarias, Clippy y build optimizado. `rustfmt --check` pasó para archivos R3. El formato global señaló diferencias preexistentes en `config.rs` y `models.rs`. |
| Inicio y persistencia de Pixels | PASS. La API aceptó un evento mientras MongoDB quedaba fuera de su red, conservó liveness y devolvió 429 para el segundo intento dentro del cooldown. Después recuperó la conexión sin reiniciar, hidrató otra coordenada y confirmó la operación en cola sin perder el color admitido. |
| Orden en MongoDB | PASS. Un reenvío exacto se confirmó mediante lectura de mayoría. Una operación de una época anterior dejó intacto el color de la versión nueva, con un solo documento en esa coordenada. |
| Failover preliminar y apagado | PASS. En la ejecución final, `mongo-node-2` asumió el rol de PRIMARY de `pixels-nosqldb`. La API conservó el mismo proceso y verificó con mayoría las escrituras previa y posterior. La semilla se reintegró como SECONDARY. SIGTERM drenó el evento final. El resumen del smoke terminó con 3 aceptados y 3 confirmados, sin pendientes, fallidos ni desconocidos. |
| Chat | PASS. Con la URI multi-host de rs0 y la cuenta de Chat, la prueba obtuvo HTTP 201 tras recuperar la dependencia de autorización, HTTP 200 al repetir el identificador y un solo mensaje con su outbox bajo lectura majority. |
| Pruebas pendientes | NOT RUN para un cambio de PRIMARY mientras se escribe desde Chat, stack completo y regresión S1–S5, k6, y mediciones definitivas de RTO/RPO. El smoke de Pixels confirma recuperación en el sandbox y deja abierta la evaluación bajo carga en Ubuntu. |

Evidencias sanitizadas: [estado del sandbox](evidencia/R3/prompt05-recuperacion.txt), [Git y Compose](evidencia/R3/prompt05-estatico.txt), [Rust y build](evidencia/R3/prompt05-rust.txt), [orden en rs0](evidencia/R3/prompt05-replay.txt), [Chat](evidencia/R3/prompt05-chat.txt) y [Pixels y failover](evidencia/R3/prompt05-pixels.txt).


## 19. Remediación y preparación de entrega

La [matriz C1–C7](R3-REMEDIACION.md) registra la corrección de P1. La operación observada con 21 094 ms en cola conservó el primer intento y se confirmó por mayoría. Las pruebas separadas con SIGKILL registraron 7,025 s para la primera observación durable de Pixels y 5,870 s para la primera escritura verificada de Chat. Los dos tiempos son preliminares.

El [informe autónomo](R3-AUTONOMOUS-EXECUTION-REPORT.md) reúne evidencias, límites y aceptación. El [procedimiento de Ubuntu](R3-UBUNTU-DEPLOYMENT.md) y el [runbook](R3-EXPERIMENT-RUNBOOK.md) dejan pendientes la aceptación integrada y la matriz de rendimiento.
