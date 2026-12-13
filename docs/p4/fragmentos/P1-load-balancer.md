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

**Resultado** (medido sobre `main` `f1fc08f`, arquitectura integrada del P4, 12-dic-2026):
throughput máximo **1,94×** y **2,88×**; p95 a 200 VUs **−56,5 %**; desviación máxima del
reparto **1,31 %**; **0 duplicados** (180 eventos con 3 réplicas); **0 %** de errores en
las 21 corridas. Las 5 medidas se cumplen (`criterios.json`: `Resultado P1: OK`).

### 2. Limitación en la línea base (Prototipo 3)

- **Una sola instancia limitada por CPU.** Con N = 1 la réplica trabaja al 97–99 % de
  CPU y `board-db` al 18–28 %. El throughput se queda en ≈ 145 req/s desde 10 VUs; más
  usuarios solo alargan la cola: p95 de 104 ms (10 VUs) a 3 594 ms (400 VUs).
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
| 1 | 10 | 146,3 | 103,9 | 0 | 98,6 % | 17,6 % | — |
| 1 | 200 (×3) | 143,4 ± 0,5 | 1 873,5 | 0 | 97,0 % | 22,0 % | — |
| 1 | 400 | 147,7 | 3 594,1 | 0 | 97,6 % | 20,8 % | — |
| 2 | 10 | 285,9 | 63,6 | 0 | 98,1 % | 34,2 % | 0,40 % |
| 2 | 200 (×3) | 265,0 ± 1,8 | 1 063,7 | 0 | 98,2 % | 51,2 % | 0,30 % |
| 2 | 400 | 255,0 | 2 123,1 | 0 | 97,6 % | 43,0 % | 0,16 % |
| 3 | 10 | 424,8 | 57,5 | 0 | 92,2 % | 55,8 % | 0,53 % |
| 3 | 200 (×3) | 365,4 ± 3,3 | 815,1 | 0 | 99,4 % | 65,1 % | 1,07 % |
| 3 | 400 | 369,2 | 1 494,5 | 0 | 99,2 % | 65,3 % | 1,16 % |

(Tabla completa con 50 y 100 VUs en `resumen.md`.)

**Repetición sobre la arquitectura final.** La campaña se corrió por primera vez el
6-dic en la rama de P1 (antes de integrar R1–R4 e I1) y se repitió el 12-dic sobre `main`
con el mismo banco y los mismos parámetros. Los resultados coinciden dentro de la
variación entre repeticiones, así que la integración no degradó el escalado:

| Medida | 6-dic (rama P1) | 12-dic (`main`, final) |
|---|---|---|
| X máx. N = 1 / 2 / 3 (req/s) | 145,3 / 287,2 / 421,2 | 147,7 / 285,9 / 424,8 |
| Escalado ×2 / ×3 | 1,98× / 2,90× | 1,94× / 2,88× |
| Caída del p95 a 200 VUs | −58,5 % | −56,5 % |
| Desviación máx. del reparto | 1,24 % | 1,31 % |
| D(collaboration-api) / D(board-db) | 6,74 / 1,36 ms | 6,61 / 1,41 ms |
| Errores / duplicados en el outbox | 0 % / 0 | 0 % / 0 |

Resultados del 6-dic en
[`resultados/1-rama-p1-06dic/`](../../../rendimiento/load-balancer/resultados/1-rama-p1-06dic/resumen.md).
Una corrida del 12-dic (N = 2, 400 VUs) se descartó y repitió porque el PC se suspendió
durante ella (k6 midió 542 s en vez de 62 s); detalle en
[`resultados/descartadas/`](../../../rendimiento/load-balancer/resultados/descartadas/LEEME.md).

![Throughput vs. VUs](../../../rendimiento/load-balancer/resultados/graficas/throughput-vs-vus.png)
![Latencia p95 vs. VUs](../../../rendimiento/load-balancer/resultados/graficas/p95-vs-vus.png)
![CPU por réplica, gateway y board-db](../../../rendimiento/load-balancer/resultados/graficas/cpu-vs-vus.png)
![Reparto entre réplicas](../../../rendimiento/load-balancer/resultados/graficas/reparto-replicas.png)

**Ley de Utilización (U = X · D).** En el nivel de mayor throughput de N = 1
(400 VUs, 147,7 req/s): D(collaboration-api) = 0,976 / 147,7 = **6,61 ms**,
D(board-db) = 0,208 / 147,7 = **1,41 ms**, D(gateway + reverse-proxy) = **0,73 ms**.
El throughput máximo previsto es X_max(N) = min(N / D_collab, 1 / D_db):

| N | Previsto (req/s) | Medido máx. (req/s) | Medido sostenido 100–400 VUs |
|---|---|---|---|
| 1 | 151,3 | 147,7 | ≈ 145 |
| 2 | 302,7 | 285,9 | ≈ 262 |
| 3 | 454,0 | 424,8 | ≈ 367 |

El cuello de botella es la CPU de las réplicas (≈ 97–100 % en todos los niveles
saturados). Con 3 réplicas `board-db` ya llega a ≈ 65 % de CPU: desde ≈ 5 réplicas
(5 / 6,61 ms ≈ 756 req/s > 1 / 1,41 ms ≈ 709 req/s) el límite sería la base de datos.
La caída de 425 a ≈ 367 req/s en N = 3 al subir los VUs coincide con el aumento de CPU
de `board-db` (56 → 65 %) y con la competencia por CPU del equipo de pruebas (6 CPU
reservadas más k6 y Docker Desktop en 16 CPU lógicas).

**Ley de Little (N = X · R, tiempo de pensar 0).** X · R promedio reproduce los VUs
configurados en las 15 combinaciones con error ≤ 5 % (máx. 4,9 % en N = 1, 400 VUs;
p. ej. N = 3, 200 VUs: 365,4 req/s × 0,550 s = 201,0), lo que confirma que las peticiones esperan en cola
dentro del sistema y no se pierden.

**Outbox con 3 réplicas** ([`outbox-duplicados.json`](../evidencia/P1/outbox-duplicados.json)):
30 tableros, 4 invitados que aceptan en paralelo y borrado de los 30 tableros → 180
eventos (120 `invite.accepted` + 60 limpiezas), **180 entregas, 0 duplicados, 0 sin
entregar**, las 3 réplicas despachando (61 / 45 / 74) y 30/30 tableros en `deleted`
en 2,7 s (12-dic, sobre `main`).

**Pruebas automáticas** (`colaboracion-module/tests/`): `test_outbox_replicas.py`
(3 despachadores concurrentes en PostgreSQL entregan cada evento una vez) y
`test_routing_release.py` (la conexión se devuelve antes de serializar y al salir de
la dependencia de permisos). 96 pruebas OK en PostgreSQL. Contrato del `gateway`:
120/120.

### 7. Regresión de seguridad S1–S5 sobre la arquitectura del P4

Resultado final sobre `main` (`f1fc08f`, 12-dic-2026) con `collaboration-api` ×3:
**122/122 OK** con el Compose por defecto y **125/125 OK** con la arquitectura completa
(R1 + R3). Detalle, método y evidencia en
[`S1-S5-regresion-seguridad.md`](S1-S5-regresion-seguridad.md) (sección 4.1 del informe).
Las réplicas quedan en las mismas redes (`app`, `net-board`) que la instancia única: S3 no
cambia.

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
- **¿Qué limita el escalado?** Hoy la CPU de cada réplica (6,61 ms por petición);
  desde ≈ 5 réplicas, `board-db` (1,41 ms por petición).
- **¿Qué cambió respecto al arreglo del pool del P3?** Agrandar el pool solo movía el
  umbral del bloqueo; ahora cada turno del threadpool devuelve su conexión y el
  threadpool es menor que el pool, así que ningún hilo espera conexión.
