## P1 — Load Balancer: escalado horizontal de `collaboration-api` tras el `gateway`

Responsable: Juan Sebastián Leguizamón Silva · Rama: `p4/p1-load-balancer` (sobre `p4/r4-…` de R4) · ADR: [`0022-load-balancer-escalado-horizontal.md`](../../adr/0022-load-balancer-escalado-horizontal.md)

### 1. Escenario de rendimiento y escalabilidad (6 partes)

| Parte | Contenido |
|---|---|
| **Fuente** | N usuarios concurrentes (10 → 50 → 100 → 200 → 400 VUs) consultando sus tableros |
| **Estímulo** | Peticiones concurrentes sin pausa a `GET /api/boards` y `GET /api/boards/{id}` por `reverse-proxy` (HTTPS, TLS 1.3) → `gateway` |
| **Artefacto** | Balanceador Nginx del `gateway` (`upstream collaboration_pool`) + pool de réplicas de `collaboration-api` (×1, ×2, ×3) + `board-db` |
| **Entorno** | Sobrecarga controlada: cada réplica de `collaboration-api` acotada a 1 CPU / 512 MiB (igual que `gateway`, `reverse-proxy` y `board-db` con 1 GiB); S1–S5 activos |
| **Respuesta** | El `gateway` reparte las peticiones entre las réplicas sanas (`least_conn`) sin afinidad de sesión (JWT sin estado), aparta una réplica que falla y reintenta en otra; el outbox no duplica eventos con varias réplicas |
| **Medida** | Throughput máximo ≥ 1,8× con 2 réplicas y ≥ 2,4× con 3; p95 en el nivel clave (200 VUs) −45 % o más; desviación del reparto < 10 %; 0 eventos duplicados en el outbox; 0 % de errores |

**Resultado:** throughput máximo **1,98×** y **2,90×**; p95 a 200 VUs **−58,5 %**;
desviación máxima **1,24 %**; **0 duplicados** (180 eventos con 3 réplicas); **0 %**
de errores en las 21 corridas.

### 2. Limitación en la línea base (Prototipo 3)

- **Una sola instancia limitada por CPU.** Con N = 1 la réplica trabaja al 96–98 % de
  CPU y `board-db` al 17–26 %. El throughput se queda en ≈ 140 req/s desde 10 VUs; más
  usuarios solo alargan la cola: p95 de 113 ms (10 VUs) a 3 559 ms (400 VUs).
- **El outbox duplicaba con varias réplicas.** El despachador leía los pendientes sin
  bloquearlos: con 3 despachadores concurrentes sobre PostgreSQL, 60 eventos se
  entregaban **180 veces** (`tests/test_outbox_replicas.py` sin `SKIP LOCKED`).
- **Despachadores por petición.** Cada invitación aceptada o tablero borrado lanzaba un
  despachador propio; con 24 aceptaciones simultáneas la réplica se congelaba
  (`/health` tardó 25 s).
- **Colapso por encima de la saturación.** Hilos y conexiones se bloqueaban entre sí
  (25 conexiones `idle in transaction`, réplica al 0 % de CPU): con N = 1 el throughput
  caía de 152 a **4 req/s** con 46–63 % de errores. Evidencia:
  [`resultados/0-antes-colapso-pool/`](../../../rendimiento/load-balancer/resultados/0-antes-colapso-pool/resumen.md).

### 3. Tácticas arquitectónicas aplicadas (Bass)

| Táctica (Bass) | Categoría | Cómo se aplica |
|---|---|---|
| **Increase resources** | Manage Resources | N réplicas de `collaboration-api`, cada una con su CPU (`--scale collaboration-api=N`) |
| **Maintain multiple copies of computations** | Manage Resources | Réplicas activas idénticas y sin estado (JWT): cualquiera atiende cualquier petición |
| **Schedule resources** | Manage Resources | `least_conn` en el `gateway`: cada petición va a la réplica con menos peticiones en curso |
| **Introduce concurrency** | Manage Resources | Las réplicas atienden en paralelo; el outbox despacha en paralelo con `FOR UPDATE SKIP LOCKED` sin duplicar |
| **Bound queue sizes** | Manage Resources | Threadpool acotado (20) por debajo del pool de conexiones (25) y conexión devuelta al final de cada turno: ningún hilo espera conexión |
| **Reduce computational overhead** | Control Resource Demand | `keepalive` del `gateway` hacia las réplicas (sin abrir una conexión TCP por petición) |

### 4. Patrón aplicado: Load Balancer (réplicas activas sin estado)

El `gateway` (Nginx) actúa como balanceador frente al pool `collaboration_pool`. El
miembro del pool es el nombre de servicio con `resolve`: el DNS de Docker devuelve una
IP por réplica y Nginx las incorpora o retira al escalar sin reiniciarse. Las réplicas
no guardan estado de sesión (el JWT viaja en cada petición) y comparten `board-db`; el
outbox transaccional coordina a las réplicas en la base de datos con `SKIP LOCKED`.

Archivos: `gateway/templates/05-upstreams.conf.template`,
`gateway/templates/snippets/api-routes.conf.template`,
`colaboracion-module/app/{outbox.py,database.py,routing.py,permissions.py,main.py,config.py}`.

### 5. Decisiones y alternativas

Ver [ADR 0022](../../adr/0022-load-balancer-escalado-horizontal.md): `least_conn` +
`resolve` en lugar del `proxy_pass` por variable; pool por réplica de 15 + 10 (+ 2 del
outbox) para que 3 réplicas usen 81 de las 100 conexiones de `board-db` sin tocar la
base de datos (artefacto de R1); conexión devuelta en cada turno del threadpool en
lugar de agrandar el pool; `SKIP LOCKED` en lugar de elegir una réplica líder para el
outbox.

### 6. Pruebas de rendimiento y análisis

**Cómo reproducir** (desde la raíz del repo, con Docker; unos 30 min):

```bash
docker compose -p p4lb --env-file .env.example -f docker-compose.yml \
  -f notifications-module/compose.gateway.yml \
  -f rendimiento/load-balancer/compose.override.yml up -d --build --wait
python rendimiento/load-balancer/campana.py       # N = 1, 2, 3 × 10/50/100/200/400 VUs × 60 s
python rendimiento/load-balancer/analizar.py      # tablas, gráficas y OK/FAIL de la medida
python rendimiento/load-balancer/outbox_duplicados.py   # con --scale collaboration-api=3
```

Metodología: k6 0.54 en la red `edge` (entra por `reverse-proxy` como un navegador),
10 usuarios con 5 tableros cada uno, carga cerrada sin tiempo de pensar, 60 s por nivel
tras 15 s de calentamiento, 3 repeticiones en 200 VUs. `docker stats` cada ≈ 2 s y
reparto contado en el access log del `gateway` (`up=`). El override del banco solo
añade las cuotas de CPU y sube los límites por IP de S2 (todo k6 sale de una IP).

**Resultados** ([`resumen.md`](../../../rendimiento/load-balancer/resultados/resumen.md),
[`criterios.json`](../../../rendimiento/load-balancer/resultados/criterios.json)):

| N | VUs | X (req/s) | p95 (ms) | Error % | CPU réplica | CPU `board-db` | Desv. reparto |
|---|---|---|---|---|---|---|---|
| 1 | 10 | 136,5 | 113,0 | 0 | 97,6 % | 16,7 % | — |
| 1 | 200 (×3) | 140,4 ± 3,8 | 1 909,0 | 0 | 96,9 % | 20,5 % | — |
| 1 | 400 | 145,3 | 3 559,3 | 0 | 98,0 % | 19,8 % | — |
| 2 | 10 | 287,2 | 63,2 | 0 | 97,9 % | 33,5 % | 1,04 % |
| 2 | 200 (×3) | 265,2 ± 3,6 | 1 053,9 | 0 | 97,1 % | 49,6 % | 0,86 % |
| 2 | 400 | 268,1 | 2 029,1 | 0 | 96,0 % | 37,9 % | 0,42 % |
| 3 | 10 | 421,2 | 59,1 | 0 | 86,0 % | 50,3 % | 0,56 % |
| 3 | 200 (×3) | 368,9 ± 0,2 | 792,5 | 0 | 98,6 % | 64,6 % | 1,16 % |
| 3 | 400 | 369,1 | 1 497,2 | 0 | 98,7 % | 64,4 % | 0,70 % |

(Tabla completa con 50 y 100 VUs en `resumen.md`.)

![Throughput vs. VUs](../../../rendimiento/load-balancer/resultados/graficas/throughput-vs-vus.png)
![Latencia p95 vs. VUs](../../../rendimiento/load-balancer/resultados/graficas/p95-vs-vus.png)
![CPU por réplica, gateway y board-db](../../../rendimiento/load-balancer/resultados/graficas/cpu-vs-vus.png)
![Reparto entre réplicas](../../../rendimiento/load-balancer/resultados/graficas/reparto-replicas.png)

**Ley de Utilización (U = X · D).** En el nivel de mayor throughput de N = 1
(400 VUs, 145,3 req/s): D(collaboration-api) = 0,980 / 145,3 = **6,74 ms**,
D(board-db) = 0,198 / 145,3 = **1,36 ms**, D(gateway + reverse-proxy) = **0,76 ms**.
El throughput máximo previsto es X_max(N) = min(N / D_collab, 1 / D_db):

| N | Previsto (req/s) | Medido máx. (req/s) | Medido sostenido 100–400 VUs |
|---|---|---|---|
| 1 | 148,3 | 145,3 | ≈ 140 |
| 2 | 296,5 | 287,2 | ≈ 265 |
| 3 | 444,8 | 421,2 | ≈ 369 |

El cuello de botella es la CPU de las réplicas (≈ 97–100 % en todos los niveles
saturados). Con 3 réplicas `board-db` ya llega a ≈ 65 % de CPU: desde ≈ 5 réplicas
(5 / 6,74 ms ≈ 742 req/s > 1 / 1,36 ms ≈ 735 req/s) el límite sería la base de datos.
La caída de 421 a ≈ 369 req/s en N = 3 al subir los VUs coincide con el aumento de CPU
de `board-db` (50 → 65 %) y con la competencia por CPU del equipo de pruebas (6 CPU
reservadas más k6 y Docker Desktop en 16 CPU lógicas).

**Ley de Little (N = X · R, tiempo de pensar 0).** X · R promedio reproduce los VUs
configurados en las 15 combinaciones con error ≤ 4 % (p. ej. N = 3, 200 VUs:
368,9 req/s × 0,545 s = 201,0), lo que confirma que las peticiones esperan en cola
dentro del sistema y no se pierden.

**Outbox con 3 réplicas** ([`outbox-duplicados.json`](../evidencia/P1/outbox-duplicados.json)):
30 tableros, 4 invitados que aceptan en paralelo y borrado de los 30 tableros → 180
eventos (120 `invite.accepted` + 60 limpiezas), **180 entregas, 0 duplicados, 0 sin
entregar**, las 3 réplicas despachando (70 / 35 / 75) y 30/30 tableros en `deleted`
en 2,6 s.

**Pruebas automáticas** (`colaboracion-module/tests/`): `test_outbox_replicas.py`
(3 despachadores concurrentes en PostgreSQL entregan cada evento una vez) y
`test_routing_release.py` (la conexión se devuelve antes de serializar y al salir de
la dependencia de permisos). 96 pruebas OK en PostgreSQL. Contrato del `gateway`:
120/120.

### 7. Regresión de seguridad S1–S5 sobre la arquitectura del P4

`python scripts/verify_p4_security.py --levantar` levanta el stack con la
configuración normal (sin el override del banco), `collaboration-api` ×3 y el Circuit
Breaker de R4, y corre los 5 scripts del P3
([`resumen.md`](../evidencia/seguridad/resumen.md)):

| Escenario | Comprobación | OK | FAIL |
|---|---|---|---|
| S1 | Secure Channel (TLS 1.3, HSTS, captura sin secretos) | 12 | 0 |
| S2 | Reverse Proxy (41/41 ataques, 5/5 controles, 28/28 rechazos sin upstream) | 46 | 0 |
| S3 | Segmentación de red (zonas y egreso) | 43 | 0 |
| S4 | Sesión JWT y refresh rotatorio | 10 | 0 |
| S5 | RBAC + Authorizer (11 comprobaciones, matriz de 144 celdas) | 11 | 0 |

**122 comprobaciones OK, 0 FAIL**, código `p4/p1-load-balancer@47fd6c6`. Las réplicas
quedan en las mismas redes (`app`, `net-board`) que la instancia única: S3 no cambia.

### 8. Cambios en las vistas

Ver [`docs/p4/diagramas/CAMBIOS-P1.md`](../diagramas/CAMBIOS-P1.md).

### 9. Preguntas clave para la sustentación

- **¿Por qué no basta con más workers de Uvicorn?** Escalaría dentro de un contenedor,
  pero sin balanceador ni réplicas independientes: un fallo del contenedor sigue
  tirando todo el servicio, y no es el patrón pedido.
- **¿Cómo se entera el `gateway` de una réplica nueva?** `resolve` vuelve a consultar
  el DNS de Docker (resolver con `valid=10s`); cada IP es un miembro del pool.
- **¿Por qué no se duplican los eventos del outbox?** `FOR UPDATE SKIP LOCKED`: la
  réplica que lee una fila la bloquea hasta su commit y las demás la saltan.
- **¿Qué limita el escalado?** Hoy la CPU de cada réplica (6,74 ms por petición);
  desde ≈ 5 réplicas, `board-db` (1,36 ms por petición).
- **¿Qué cambió respecto al arreglo del pool del P3?** Agrandar el pool solo movía el
  umbral del bloqueo; ahora cada turno del threadpool devuelve su conexión y el
  threadpool es menor que el pool, así que ningún hilo espera conexión.
