# ADR 0022 — Load Balancer: escalado horizontal de `collaboration-api` tras el `gateway`

- **Estado:** Aceptado
- **Fecha:** 2026-12-06
- **Autor:** Juan Sebastián Leguizamón Silva (Escenario de rendimiento P1 · Prototipo 4)
- **Relacionado con:** ADR 0012 (Reverse Proxy endurecido · S2), ADR 0013 (segmentación de redes · S3), ADR 0015 (RBAC PDP/PEP · S5), ADR 0023 (Circuit Breaker PEP ↔ PDP · R4), ADR 0024 (Service Discovery · R2), ADR 0025 (Replication `board-db` · R1)

---

## 1. Contexto y problema

`collaboration-api` es la autoridad de tableros, membresías e invitaciones y el PDP de
la autorización (S5): lo consultan el navegador (por `reverse-proxy` → `gateway`),
`web-ssr`, `pizarra-api` y `chat-api`. En el Prototipo 3 corría como **una sola
instancia** de un único proceso Uvicorn y el estudio de rendimiento del P3 ya mostraba
que su CPU era el cuello de botella (≈ 96–101 % de CPU con `board-db` por debajo del
20 %).

Con 1 CPU por contenedor, la medición de este escenario (final, sobre `main` el
12-dic-2026) da una demanda de servicio de **6,61 ms de CPU por petición** en
`collaboration-api` frente a **1,41 ms** en `board-db`. Por la Ley de Utilización, una
instancia no puede pasar de 1 / 6,61 ms ≈ **151 req/s**, aunque la base de datos
admitiría ≈ 709 req/s. Más usuarios solo alargan la cola: con 1 réplica, el p95 sube de
104 ms (10 VUs) a 3 594 ms (400 VUs) con el throughput clavado en ≈ 145 req/s.

Para escalar con réplicas había tres impedimentos en el código:

1. **El outbox no admitía varias réplicas.** Cada instancia corre su despachador y leía
   los mismos eventos pendientes sin bloquearlos. Una prueba con PostgreSQL lo
   reproduce: con 3 despachadores concurrentes, **60 eventos se entregaban 180 veces**.
2. **Cada petición lanzaba su propio despachador.** `accept_invite` y `delete_board`
   ejecutaban `dispatch_pending_once` como tarea de fondo. Con 24 aceptaciones
   simultáneas, varios despachadores competían por el pool del outbox y, como consultan
   la BD de forma síncrona dentro del *event loop*, la réplica se congelaba (`/health`
   tardó 25 s).
3. **Bloqueo entre hilos y conexiones por encima de la saturación.** Los endpoints son
   síncronos: FastAPI usa un turno del threadpool para la dependencia de permisos, otro
   para el endpoint y otro para serializar la respuesta, y la sesión no soltaba la
   conexión entre turnos. Con carga sostenida, todas las conexiones quedaban
   `idle in transaction` en peticiones que esperaban hilo y todos los hilos esperaban
   conexión: con 1 réplica el throughput caía de 152 a 4 req/s con 46–63 % de errores
   (`QueuePool ... connection timed out`) y la réplica al 0 % de CPU. Es el mismo
   bloqueo que el estudio del P3 atenuó agrandando el pool; agrandarlo solo mueve el
   umbral.

## 2. Decisión

Aplicar el **Load Balancer Pattern** con réplicas activas sin estado de
`collaboration-api` detrás del `gateway`, y adaptar el servicio para que N réplicas
compartan `board-db` sin duplicar efectos ni bloquearse.

### 2.1. Balanceador en el `gateway` (`gateway/templates/05-upstreams.conf.template`)

```nginx
upstream collaboration_pool {
  zone collaboration_pool 64k;
  least_conn;
  server ${COLLABORATION_API_UPSTREAM} resolve max_fails=1 fail_timeout=5s;
  keepalive 32;
  keepalive_timeout 4s;
}
```

- **`resolve` + `zone`** (Nginx ≥ 1.27.3; la imagen es 1.27.5): el nombre
  `collaboration-api` se vuelve a consultar al DNS de Docker y cada IP devuelta es un
  miembro del pool. `docker compose up --scale collaboration-api=N` agrega o retira
  réplicas sin reiniciar Nginx.
- **`least_conn`**: cada petición va a la réplica con menos peticiones en curso; con
  réplicas iguales reparte como round-robin, pero no carga más a una réplica lenta.
- **Retiro pasivo** (`max_fails=1`, `fail_timeout=5s`) y reintento en otra réplica con
  el `proxy_next_upstream` por defecto (`error timeout`, solo métodos idempotentes).
- **`keepalive`** hacia las réplicas, con `keepalive_timeout` (4 s) menor que el
  keep-alive de Uvicorn (5 s) para no reutilizar una conexión ya cerrada.
- Las tres rutas de Colaboración (`/api/boards`, `/api/boards/...`, `/api/invites/...`)
  hacen `proxy_pass http://collaboration_pool` con `Connection ""`. El access log
  (`up=$upstream_addr`) registra qué réplica atendió cada petición.

### 2.2. Outbox con varias réplicas (`colaboracion-module/app/outbox.py`)

- El lote se lee con **`SELECT … FOR UPDATE SKIP LOCKED`**: una fila pendiente la toma
  una sola réplica y las demás la saltan sin esperar.
- **Un único despachador por réplica.** Las rutas que encolan eventos solo lo despiertan
  (`request_dispatch` → `OutboxWorker.wake()`); ya no lanzan despachadores propios.
- **Cierre del borrado coordinado sin esperar bloqueos.** Al final de cada lote, los
  tableros en `deleting` cuya limpieza de Canvas y Chat terminó pasan a `deleted`
  (`_finalize_deleted_boards`, también con `SKIP LOCKED`). Si las dos limpiezas se
  despachan en réplicas distintas, el lote siguiente cierra el borrado.
- Cada envío deja `outbox delivery event_id=… replica=…` en el log, para contar entregas
  por evento y por réplica.

### 2.3. Conexiones por réplica (`database.py`, `routing.py`, `permissions.py`, `main.py`)

- **Pool por réplica** configurable (`DB_POOL_SIZE=15`, `DB_MAX_OVERFLOW=10`,
  `DB_POOL_TIMEOUT_SECONDS=5`, `pool_pre_ping`) y **pool propio del outbox**
  (`OUTBOX_DB_POOL_SIZE=2`). Con 3 réplicas: 3 × 27 = **81 conexiones**, por debajo de
  `max_connections = 100` de `board-db`, sin cambiar la base de datos.
- **Cada turno del threadpool devuelve su conexión al terminar:** la dependencia
  `require_action` cierra su transacción de lectura (`end_read_transaction`) y
  `ReleaseSessionRoute` cierra la sesión del endpoint en su mismo hilo, antes de
  serializar. Con `expire_on_commit=False` los objetos siguen cargados.
- **Threadpool acotado** por debajo del pool (`APP_THREADPOOL_TOKENS = 20 < 25`): como
  solo un hilo en ejecución retiene conexión, siempre hay una conexión libre para cada
  hilo.

## 3. Alternativas consideradas

| Alternativa | Motivo de descarte |
|---|---|
| **Más workers de Uvicorn en un solo contenedor** (`--workers N`) | Escala dentro de un contenedor pero no es el patrón pedido: no hay balanceador visible ni réplicas independientes que puedan caer o moverse; un fallo del contenedor sigue tirando todo el servicio. |
| **Seguir con `proxy_pass` por variable** (round-robin implícito sobre las IP del DNS) | Ya repartía, pero sin `least_conn`, sin estado compartido entre workers de Nginx, sin `keepalive` y sin una configuración donde el balanceo sea explícito. |
| **Subir `max_connections` de `board-db`** para mantener el pool de 50 del P3 | `board-db` es el artefacto de R1 (Replication). Bajar el pool por réplica deja el margen en la base de datos sin tocar su configuración; con el arreglo de 2.3 un pool de 25 basta. |
| **Agrandar el pool para evitar el bloqueo** (arreglo del P3) | Solo mueve el umbral: el bloqueo reaparece con más carga. Soltar la conexión en cada turno lo elimina. |
| **Elección de líder** para que una sola réplica despache el outbox | Añade coordinación y un punto de fallo; con `SKIP LOCKED` todas las réplicas despachan en paralelo sin duplicar. |

## 4. Consecuencias

### Positivas

- **Escalado casi lineal** hasta 3 réplicas (medición final sobre `main`, 12-dic-2026):
  throughput máximo 148 → 286 → 425 req/s (**1,94×** y **2,88×**); sostenido con
  100–400 VUs, 145 → 262 → 367 req/s (1,81× y 2,54×). El máximo predicho por la Ley de
  Utilización, min(N / 6,61 ms, 1 / 1,41 ms) = 151 / 303 / 454 req/s, queda entre 2 y
  7 % por encima de lo medido. La primera campaña (6-dic, rama de P1) dio 1,98× y 2,90×:
  la integración de R1–R4 e I1 no cambió el escalado.
- **Latencia:** el p95 con 200 VUs baja de 1 874 a 1 064 y 815 ms (**−56,5 %** con 3
  réplicas).
- **Reparto equitativo:** desviación máxima de **1,31 %** respecto a 1/N en todas las
  corridas con N ≥ 2.
- **Estabilidad por encima de la saturación:** 0 % de errores en las 21 corridas; antes
  del arreglo de 2.3 el sistema colapsaba a ≈ 4 req/s.
- **0 eventos duplicados** con 3 réplicas: 180 eventos del outbox, 180 entregas.
- **Sin regresión de seguridad:** S1–S5 con 3 réplicas sobre `main`: 122/122 OK con el
  Compose por defecto y 125/125 con R1 + R3 (`docs/p4/fragmentos/S1-S5-regresion-seguridad.md`).
- Base para R2 (Service Discovery), que reutiliza el pool resuelto por DNS, y para R4,
  cuyos PEP consultan al PDP replicado.

### Compromisos

- **`board-db` pasa a ser el siguiente cuello de botella:** con 3 réplicas llega a
  ≈ 65 % de CPU. Con la demanda medida, desde ≈ 5 réplicas el límite sería la base de
  datos (1 / 1,36 ms ≈ 735 req/s).
- **El throughput máximo de N = 3 baja de 421 (10 VUs) a ≈ 369 req/s sostenidos:** las
  6 CPU reservadas del banco (3 réplicas, `gateway`, `reverse-proxy`, `board-db`)
  compiten con k6 y con Docker Desktop en el mismo equipo de 16 CPU lógicas, y
  `board-db` sube de 50 % a 65 % de CPU.
- Los PEP (`pizarra-api`, `chat-api`) llegan a `collaboration-api` por el DNS de Docker,
  no por el `gateway`; su reparto entre réplicas lo decide el DNS.
- `alembic upgrade head` corre al arrancar cada réplica: sobre una BD nueva conviene
  levantar con 1 réplica y luego escalar.
