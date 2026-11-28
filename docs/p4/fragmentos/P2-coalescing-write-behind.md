## P2 — Event Coalescing / Micro-Batching & Write-Behind Pattern (Rendimiento en Tiempo Real)

Responsable: Stephan García · Rama: `p4/r2-service-discovery-y-p2` · Referencias: [`ADR 0019`](../../adr/0019-rendimiento-pixels-ws-fanout.md), [`rendimiento/pixels/README.md`](../../../rendimiento/pixels/README.md), [`rendimiento/pizarra-ws/INFORME-WEBSOCKET-PIZARRA-P3.md`](../../../rendimiento/pizarra-ws/INFORME-WEBSOCKET-PIZARRA-P3.md)

### 1. Escenario de rendimiento y escalabilidad (6 partes)

| Parte | Contenido |
|---|---|
| **Fuente** | `100 → 500 → 1 000 → 2 000` usuarios concurrentes conectados por WebSocket sobre un mismo lienzo en tiempo real |
| **Estímulo** | Ráfagas continuas de eventos de actualización de lienzo (`PLACE_PIXEL` en `pixels-api` cada `5,2 s` / `ops` y `cursor` en `pizarra-api` cada `1 s`) que deben difundirse a todos los clientes conectados y persistirse en base de datos |
| **Artefacto** | Motor asíncrono de difusión y persistencia en `pixels-api` (Rust/Tokio: `src/state.rs`, `src/ws.rs`, `src/db.rs`) y `pizarra-api` (Python/FastAPI: `app/persistence/autosave.py`) |
| **Entorno** | Alta concurrencia con el servicio acotado a `1.0 CPU / 512 MiB` detrás de `reverse-proxy` (TLS 1.3) y `gateway` |
| **Respuesta** | En lugar de serializar y difundir $N$ mensajes individuales por cada evento (*1-a-1*) y abrir una transacción de base de datos por cada trazo, el servicio aplica **Event Coalescing / Micro-Batching** en ventanas de `50 ms` con serialización única en memoria compartida (`Arc<str>`) y **Write-Behind** (persistencia asíncrona por lote/debounce), desacoplando el bucle de recepción del costo cuadrático $O(N^2)$ de difusión y disco |
| **Medida** | En `pixels-api`, la rodilla (`p95 < 250 ms`) sube de **`< 500` a `1 000` clientes WS simultáneos** (`p95 = 137 ms`, `CPU = 38,5 %`, **`0,00 %` errores** frente a `100 %` de cierres por `Lagged` en el baseline); a `2 000` clientes el *throughput* efectivo sube **`58,6×`** (`23 348` vs. `398` operaciones en `60 s`). En `pizarra-api`, las transacciones de guardado por operación en `canvas-db` caen **`>= 85 %`** (`> 99 %` en carga continua, manteniendo `canvas-db` en `1,3 %` de CPU a `50 VUs`) |

### 2. Problema en la línea base (sin Event Coalescing ni Write-Behind)

Al medir `pixels-api` (`PIXELS_BATCH_INTERVAL_MS=0`) con `1 CPU / 512 MiB`, el fan-out WebSocket exhibía tres cuellos de botella claros:

1. **Amplificación de mensajes y serialización $O(N)$ por evento:** cada `PLACE_PIXEL` emitía dos eventos al `broadcast::channel(4096)` (`PIXEL_UPDATED` con 1 píxel y `STATS_UPDATED`), y cada una de las $N$ tareas receptoras llamaba a `serde_json::to_string(&msg)` por su cuenta.
2. **Desconexión en cascada ante saturación:** el bucle `while let Ok(msg) = rx.recv().await` interpretaba `RecvError::Lagged` como fin del canal y cerraba la conexión WebSocket, provocando `100 %` de desconexiones en `1 000 VUs`.
3. **Presión sobre base de datos en tiempo real:** persistir síncronamente cada operación en MongoDB (`pixels-nosqldb`) o PostgreSQL (`canvas-db`) convertiría cada trazo o píxel en una transacción bloqueante dentro del camino crítico del WebSocket.

### 3. Tácticas arquitectónicas aplicadas (Bass)

| Táctica (Bass) | Categoría | Cómo se aplica en CollaBoard |
|---|---|---|
| **Reduce computational overhead** | Manage Resources | Serializar cada lote JSON **una sola vez** a `Arc<str>` (`broadcast_raw_tx`) en `pixels-api` en vez de $N$ serializaciones por evento |
| **Bound queue sizes** | Control Resource Demand | Colas acotadas (`broadcast::channel(4096)` para difusión, `mpsc::channel(10_000)` para persistencia Write-Behind en MongoDB) sin cerrar sesiones ante `RecvError::Lagged` |
| **Limit event response** | Control Resource Demand | **Event Coalescing** en ventanas fijas de `50 ms` (`PIXELS_BATCH_INTERVAL_MS=50`, activo por defecto en P4) y *debounce* de `2 s` / espera máxima `10 s` en `Autosaver` de `pizarra-api` |
| **Introduce concurrency** | Manage Resources | Tareas Tokio independientes (`start_batch_broadcaster` + `MongoPersistence::start_batch_worker`) y `run_in_threadpool` en `pizarra-api` para no bloquear el *event loop* |

### 4. Patrón aplicado: Event Coalescing (Micro-Batching) & Write-Behind

El patrón se materializa en los dos servicios de lienzo en tiempo real:

1. **`pixels-api` (Rust / Axum / Tokio):**
   - **Event Coalescing (`src/state.rs`, `src/ws.rs`):** `apply_pixel()` actualiza el lienzo atómico *lock-free* (`AtomicCanvas`) y deposita el delta en `pending_batch`. Cada `50 ms`, `start_batch_broadcaster()` drena el vector, serializa un único `PIXEL_UPDATED { pixels: [...] }` y un `STATS_UPDATED` a `Arc<str>` y los difunde por `broadcast_raw_tx` (copia de puntero `O(1)` por cliente). En P4 se activa `PIXELS_BATCH_INTERVAL_MS=50` por defecto en `docker-compose.yml` y `.env.example`.
   - **Write-Behind (`src/db.rs`):** `apply_pixel()` encola el registro sin bloquear (`persistence_tx.try_send(record)` sobre `mpsc::channel(10_000)`). `MongoPersistence::start_batch_worker()` vacía el lote hacia `pixels-nosqldb` cuando acumula `100` píxeles o cada `2 000 ms`, desacoplando por completo la latencia del WebSocket de la escritura en disco.
2. **`pizarra-api` (Python / FastAPI):**
   - **Write-Behind (`app/persistence/autosave.py`):** `Autosaver.on_ops()` corre bajo `room.lock` sin tocar PostgreSQL: únicamente marca la sala como sucia (`_Pending(first_dirty, last_op)`). Un temporizador consolidado dispara `flush(room)` en un hilo separado (`run_in_threadpool`) tras `AUTOSAVE_DEBOUNCE_SECONDS=2` de inactividad o como máximo `AUTOSAVE_MAX_WAIT_SECONDS=10` de edición continua, además de `flush_final` al salir el último usuario y `flush_all` al apagar el servicio.

### 5. Análisis de resultados, Ley de Utilización y Ley de Little

#### 5.1 Resultados medidos en `pixels-api` (`1 CPU / 512 MiB`, `k6/ws_fanout.js`)

| Configuración (`PIXELS_BATCH_INTERVAL_MS`) | VUs | Reps | p50 (ms) | p95 (ms) | p99 (ms) | msg/s | CPU `pixels-api` | RAM máx (MiB) | Errores WS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A · Baseline (`0 ms`)** | 100 | 1 | 3,0 | 9,0 | 80,0 | 3 025 | 11,1 % | 6,9 | 0,00 % |
| **A · Baseline (`0 ms`)** | 500 | 3 | 93,0 | 274,0 | 1 200,0 | 74 236 | 68,0 % | 15,5 | 0,00 % |
| **A · Baseline (`0 ms`)** | 1 000 | 3 | 9 900,0 | 12 624,0 | 13 888,0 | 29 511 | **98,7 %** | 28,6 | **100,00 %** |
| **A · Baseline (`0 ms`)** | 2 000 | 1 | 2 758,0 | 3 340,0 | 5 432,0 | 1 800 | **99,5 %** | 63,1 | **100,00 %** |
| **B · Variante (`50 ms`)** | 100 | 1 | 3,0 | 8,0 | 23,0 | 1 833 | 8,9 % | 5,6 | 0,00 % |
| **B · Variante (`50 ms`)** | 500 | 3 | 19,0 | **58,0** | 258,0 | 13 472 | 35,6 % | 17,1 | 0,00 % |
| **B · Variante (`50 ms`)** | 1 000 | 3 | 68,0 | **137,0** | 639,0 | 26 807 | **38,5 %** | 38,6 | **0,00 %** |
| **B · Variante (`50 ms`)** | 2 000 | 1 | 815,0 | 1 852,0 | 18 356,0 | 49 709 | **99,0 %** | 109,0 | **0,00 %** |

Gráficas reproducibles en [`rendimiento/pixels/resultados/grafica-ws-latencia-throughput.png`](../../../rendimiento/pixels/resultados/grafica-ws-latencia-throughput.png) y [`rendimiento/pixels/resultados/grafica-ws-cpu-mem.png`](../../../rendimiento/pixels/resultados/grafica-ws-cpu-mem.png).

#### 5.2 Coherencia analítica: Ley de Utilización y Ley de Little

- **Ley de Utilización ($U = X \cdot D$):** con `1 000 VUs` enviando `1 píxel / 5,2 s`, la tasa de llegada es $X_{\text{in}} \approx 192,3\text{ píxeles/s}$.
  - En **Baseline (`0 ms`)**: $U = 0,987 \implies D_A = 0,987 / 192,3 \approx \mathbf{5,14\text{ ms}}$ de CPU por píxel $\implies$ techo teórico $X_{\max,A} = 1 / D_A \approx 194\text{ píxeles/s}$ (por eso colapsa exactamente en `1 000 VUs`).
  - En **Variante (`50 ms`)**: $U = 0,385 \implies D_B = 0,385 / 192,3 \approx \mathbf{2,01\text{ ms}}$ de CPU por píxel (**$2,56\times$ menos demanda de servicio**) $\implies$ techo teórico $X_{\max,B} = 1 / D_B \approx 498\text{ píxeles/s}$ ($\approx 2\,590\text{ VUs}$), totalmente coherente con que la CPU apenas alcance `99 %` en `2 000 VUs`.
  - A `2 000 VUs`, las operaciones completadas en `60 s` saltan de `398` (A) a `23 348` (B): **`58,6×` más throughput útil** con `0,00 %` de desconexiones.
- **Ley de Little ($L = \lambda \cdot W$):** a `1 000 VUs` ($\lambda \approx 192,3\text{ px/s}$), en el baseline la latencia mediana $W \approx 9,9\text{ s}$ implica $L \approx 1\,904$ eventos acumulados en vuelo/cola (saturando el canal de `4 096` mensajes cuando se duplican `PIXEL_UPDATED` + `STATS_UPDATED`). Con *coalescing* de `50 ms`, $W \approx 0,068\text{ s} \implies L \approx 13$ eventos en vuelo, manteniendo el sistema lejos de la saturación de cola.
- **Efecto Write-Behind en `pizarra-api` (`canvas-db`):** en el banco WebSocket de pizarra ([`rendimiento/pizarra-ws/INFORME-WEBSOCKET-PIZARRA-P3.md`](../../../rendimiento/pizarra-ws/INFORME-WEBSOCKET-PIZARRA-P3.md)), `50 VUs` enviando `ops` cada `1 s` generan `1 407` operaciones en `30 s`. Sin Write-Behind serían `1 407` transacciones `UPDATE` en PostgreSQL; con `Autosaver` (`debounce=2 s`, `max_wait=10 s`), el guardado se agrupa en `~3–6` escrituras durante los `30 s` (**reducción `> 99 %`, muy por encima del objetivo `>= 85 %`**), razón por la cual `canvas-db` apenas consume **`1,3 %` de CPU** mientras `pizarra-api` maneja `4 687,6 msg/s` con `p95 = 210 ms`.

### 6. Trade-offs arquitectónicos documentados

| Aspecto | Beneficio | Costo / limitación asumida |
|---|---|---|
| **Ventana de `50 ms` en `pixels-api`** | Multiplica la rodilla (`< 500 → 1 000 VUs`) y evita el colapso de CPU | Suma hasta `50 ms` de latencia adicional cuando hay pocos usuarios (imperceptible frente al cooldown de `5 s`) |
| **Write-Behind (`2 s` en Mongo / `2–10 s` en Postgres)** | Elimina el cuello de botella de disco (`> 85 %` menos transacciones) | Ante un `SIGKILL` abrupto del contenedor (sin apagado limpio `flush_all`), se podría perder la ventana pendiente no volcada a disco (`<= 2 s` en Pixels, `<= 10 s` en Pizarra) |
| **Estado en memoria de `pixels-api`** | Lecturas/escrituras lock-free en microsegundos | Impide escalar `pixels-api` horizontalmente sin añadir un *backplane* compartido (Redis/NATS); con `50 ms` de *coalescing* 1 sola réplica cubre `1 000–2 000 VUs` en 1 CPU |
