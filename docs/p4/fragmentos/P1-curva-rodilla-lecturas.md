## P1 (continuación) — Curva de rodilla del sistema integrado: Load Balancer + lecturas en el standby de R1

Responsable: Juan Sebastián Leguizamón Silva · Rama: `p4/pruebas-finales` · ADR:
[`0022-load-balancer-escalado-horizontal.md`](../../adr/0022-load-balancer-escalado-horizontal.md) y
[`0027-lecturas-en-standby-r1.md`](../../adr/0027-lecturas-en-standby-r1.md) ·
Banco: [`rendimiento/rodilla/`](../../../rendimiento/rodilla/README.md)

### 1. Escenario de rendimiento y escalabilidad (6 partes)

| Parte | Contenido |
|---|---|
| **Fuente** | N usuarios concurrentes (1 → 16 000 VUs) que consultan sus tableros con pausa de 1 s entre peticiones (carga cerrada, metodología del laboratorio 6) |
| **Estímulo** | `GET /api/boards` con JWT por `reverse-proxy` (HTTPS, TLS 1.3) → `gateway` |
| **Artefacto** | Balanceador del `gateway` + `collaboration-api` (×1 o ×3) + `board-db` (primario) y `board-db-replica` (hot standby síncrono de R1) |
| **Entorno** | Operación normal hasta sobrecarga; 1 CPU por contenedor (réplicas, `gateway`, `reverse-proxy`, primario y standby); R1 con `synchronous_commit=remote_apply`; un solo PC genera la carga y aloja el sistema |
| **Respuesta** | El `gateway` reparte las peticiones entre las réplicas (`least_conn`); cada réplica envía las lecturas al primario o al standby (`load_balance_hosts=random`) y las escrituras solo al primario |
| **Medida** | Rodilla (VUs y req/s), throughput máximo, latencia promedio y p95 en la rodilla, CPU del cuello de botella, % de errores por nivel y nivel de carga en el que aparecen los primeros errores |

### 2. Limitación de la arquitectura previa

- **Una sola réplica de `collaboration-api`** (`N1-r1-1-replica`, como en el P3): la API
  se satura a 300 VUs (CPU al 100 %) y el throughput se queda en **160–168 req/s**; la
  base de datos está al 42 % y el standby ocioso. A 400 VUs la latencia promedio ya es
  de 1,5 s y a 2 000 VUs de 13,4 s, exactamente R = N/X − 1 s (cola en la API).

Con el Load Balancer (3 réplicas, `A1-r1-sin-lecturas`) la API deja de ser el cuello de
botella y lo pasa a ser **el primario de `board-db`**: a partir de 500 VUs trabaja al
100 % de CPU mientras las réplicas quedan al 85 % y el standby de R1 al **1 %**. El
throughput se estanca en ≈ 370 req/s y, desde ahí, más usuarios solo alargan la cola
(R = N/X − 1 s, ley de Little). El standby existe y se paga, pero solo replica WAL.

### 3. Tácticas arquitectónicas aplicadas (Bass)

| Táctica (Bass) | Categoría | Cómo se aplica |
|---|---|---|
| **Increase resources** / **Maintain multiple copies of computations** | Manage Resources | `collaboration-api` ×3 tras el `gateway` (P1, ADR 0022) |
| **Schedule resources** | Manage Resources | `least_conn` en el `gateway`; reparto aleatorio de conexiones de lectura entre los dos nodos PostgreSQL |
| **Maintain multiple copies of data** | Manage Resources | Las lecturas (`GET`/`HEAD`) van al primario o al standby de R1; las escrituras, solo al primario (ADR 0027) |
| **Bound queue sizes** | Manage Resources | Pools de lectura y escritura ≥ threadpool (20): ningún hilo espera conexión; ≤ 96 conexiones al primario con 3 réplicas |

### 4. Patrón aplicado: Load Balancer + réplicas de lectura

- **Load Balancer** (P1): sin cambios respecto a la sección P1.
- **Réplicas de lectura** sobre el *Hot Spare* de R1: `colaboracion-module/app/database.py`
  crea un segundo engine con los hosts `board-db,board-db-replica`,
  `target_session_attrs=any` y `load_balance_hosts=random`; `get_db(request)` entrega
  una sesión de ese pool a los `GET`/`HEAD`. Con `remote_apply`, lo confirmado en el
  primario ya está aplicado en el standby, así que un `GET` posterior a un `POST` ve el
  cambio. Se activa con el overlay `docker-compose.read-replicas.yml` (requiere R1).
- `tests/test_read_replicas.py` comprueba que ningún `GET` de la API escribe (los
  recorre todos), que los `GET` usan el pool de lectura y los `POST` no, y que sin R1 el
  comportamiento es el del P1.

### 5. Pruebas de rendimiento y análisis

**Metodología.** Igual que el laboratorio 6: carga cerrada (*petición → `sleep(1)`*),
niveles de VUs, ventana medida de 60 s por nivel tras rampa y estabilización (240 s en la
fase B), monitoreo de CPU de todos los contenedores y conexiones de PostgreSQL. Rodilla:
menor nivel con throughput ≥ 95 % del máximo, confirmada con el salto de latencia y la
CPU del cuello de botella. Todas las campañas usan los mismos datos (275 tableros,
699 miembros) y las mismas cuotas de CPU. Detalle en `rendimiento/rodilla/README.md`.

**Campañas.**

| Etiqueta | Réplicas API | Lecturas | Para qué |
|---|---|---|---|
| `N1-r1-1-replica` | 1 | primario | Arquitectura previa (sin Load Balancer) |
| `A1-r1-sin-lecturas` | 3 | primario | Load Balancer solo |
| `A2-r1-con-lecturas` | 3 | primario + standby | Load Balancer + réplicas de lectura |
| `B-r1-con-lecturas` | 3 | primario + standby | Continuación de A2 hasta que aparecen errores (3 000 → 16 000 VUs) |

**Resultados (fase A, 1 → 2 000 VUs, 0 % de errores en todas).**

| Escenario | Rodilla | X máx. | Latencia prom. / p95 a 400 VUs | Cuello de botella (CPU en saturación) |
|---|---|---|---|---|
| 1 réplica, lecturas en el primario | 300 VUs · 160 req/s | 168 req/s | 1 487 ms / 1 962 ms | réplica 100 % (primario 42 %, standby 2 %) |
| 3 réplicas, lecturas en el primario | 500 VUs · 366 req/s | 379 req/s | 210 ms / 530 ms | primario 100 % (standby 1 %, réplicas 85 %) |
| 3 réplicas + lecturas en el standby | **400 VUs · 384 req/s** | **391 req/s** | **40 ms / 197 ms** | réplicas 101 % (primario 81 %, standby 77 %) |

**Load Balancer (1 → 3 réplicas).** El throughput máximo pasa de 168 a 379 req/s
(**×2,3**) y la rodilla de 300 a 500 VUs; a 400 VUs la latencia promedio baja de 1 487 a
210 ms. El cuello de botella pasa de la API al primario de `board-db`.

**Lecturas en el standby.** A 400 VUs, las lecturas en el standby suben el throughput de 331 a 384 req/s (+16 %),
bajan la latencia promedio de 210 a 40 ms (−81 %) y el p95 de 530 a 197 ms (−63 %); la
CPU del primario pasa de 95 % a 40 % y el standby asume 33 %. **El cuello de botella
sale de la base de datos y vuelve a la API**: el throughput máximo sube solo un 3 %
porque, con 1 CPU por réplica, la API topa en ≈ 390 req/s (ley del cuello de botella:
cada táctica mueve el límite al siguiente componente). El siguiente paso para subir el
techo es añadir réplicas de API, que ahora sí rinden porque la BD tiene holgura.

**Sistema completo frente a la arquitectura previa:** throughput máximo 168 → 391 req/s
(**×2,33**); a 400 VUs, latencia promedio 1 487 → 40 ms (**−97 %**) y p95 1 962 → 197 ms
(**−90 %**).

![1 réplica → 3 réplicas → 3 réplicas + lecturas en el standby](../../../rendimiento/rodilla/resultados/graficas/comparacion-p1-lecturas.png)
![Curva de rodilla: 3 réplicas + lecturas en el standby, 1 → 16 000 VUs](../../../rendimiento/rodilla/resultados/AB-r1-con-lecturas/graficas/curva-rodilla.png)
![A/B lecturas solo en el primario vs. primario + standby](../../../rendimiento/rodilla/resultados/graficas/comparacion-lecturas.png)

**Fase B: hasta que aparecen errores.**

| VUs | X (req/s) | Latencia prom. | Errores |
|---|---|---|---|
| 3 000 | 383 | 6,9 s | 0 % |
| 5 000 | 363 | 12,7 s | 0 % |
| 8 000 | 323 | 23,3 s | 0 % |
| 12 000 | 286 | 41,4 s | 0 % |
| 14 000 | 298 | 45,9 s | 0 % |
| **16 000** | **219** | 33,9 s (p95 63 s) | **54 %** |

El sistema atiende **sin un solo error hasta 14 000 usuarios concurrentes**; la latencia
crece como predice Little (R ≈ N/X − 1 s) porque las peticiones esperan en cola en lugar
de fallar. Con 16 000 VUs la espera supera los 60 s de `proxy_read_timeout`: el
`gateway` marca la réplica como caída (`max_fails=1`), las demás reciben su carga y caen
en cascada, y el resto de peticiones recibe 502 (`no live upstreams` 23 211 veces,
`upstream timed out` 11 477). Hubo además 3 respuestas 500 por `connect_timeout` de
PostgreSQL bajo CPU agotada. No hubo reinicios ni falta de memoria en ningún contenedor.

### 6. Disponibilidad de las lecturas ante el fallo del primario (R1)

Leer del standby no debe romper el *Hot Spare* de R1. `failover_lecturas.py` mantiene 10
lectores (`GET /api/boards`, ≈ 80 req/s) y un escritor (`POST /api/boards`, 1/s) por
HTTPS, detiene `board-db` a los 20 s (*fencing*: se comprueba que no corre), espera 10 s
y promueve el standby con `pg_promote()`; mide hasta 70 s.

| Medida | Resultado |
|---|---|
| Lecturas fallidas | **0 de 5 531** |
| Lecturas correctas con el primario caído y sin promover (10,7 s) | **837** |
| Escrituras fallidas | 15 de 68 (500), desde la caída hasta 5 s después de la promoción |
| RTO de escritura (caída → primer `POST 201`) | 16,2 s (10 s son la espera deliberada antes de promover) |

Las lecturas no se interrumpen: el pool de lectura descarta la conexión muerta
(`pool_pre_ping`) y libpq abre la nueva en el nodo que responde. Las escrituras
dependen de la promoción, como en R1. Evidencia:
`rendimiento/rodilla/resultados/failover-lecturas/failover-20261213T215647Z.{json,png}`.

![Failover de R1 con lecturas en el standby](../../../rendimiento/rodilla/resultados/failover-lecturas/failover-20261213T215647Z.png)

### 7. Regresión de seguridad S1–S5

La táctica cambia a qué nodo PostgreSQL se conecta la API, así que se repitió la
regresión de seguridad sobre la arquitectura completa (R1 síncrono + R3 +
`collaboration-api` ×3 + `docker-compose.read-replicas.yml`), con la configuración de
seguridad normal (sin los ajustes del banco de rendimiento):

| Escenario | OK | FAIL |
|---|---|---|
| S1 Secure Channel | 12 | 0 |
| S2 Reverse Proxy endurecido | 46 | 0 |
| S3 Network Segmentation | 46 | 0 |
| S4 Sesión JWT | 10 | 0 |
| S5 RBAC + Authorizer | 11 | 0 |

**125/125.** `board-db-replica` está en la zona de datos de `net-board`, la misma que
`board-db`: el nuevo conector no abre caminos entre zonas. Evidencia:
[`docs/p4/evidencia/seguridad/arquitectura-completa-r1-r3-lecturas/`](../evidencia/seguridad/arquitectura-completa-r1-r3-lecturas/).

### 8. Cambios en las vistas

- **C&C:** conector de lectura `collaboration-api → board-db-replica` (SQL sobre TCP,
  solo `GET`/`HEAD`), además del de replicación `board-db → board-db-replica` de R1.
- **Despliegue:** sin nodos nuevos; `board-db-replica` pasa de *spare* ocioso a atender
  lecturas.

### 9. Limitaciones y trabajo futuro

- **Un solo equipo** genera la carga y aloja el sistema (8 núcleos físicos, 16 hilos):
  k6 consume hasta 4 CPU y compite con el sistema; los hilos SMT comparten núcleo, lo que
  puede explicar que cada réplica rinda ≈ 130 req/s con 1 CPU cuando corren tres, frente
  a 168 req/s cuando corre una sola.
- **1 CPU por contenedor** para comparar con el P3, el laboratorio 6 y la campaña P1; en
  la nube los techos absolutos cambian, la forma de la curva y el cuello de botella no.
- **Toda la carga sale de una IP:** se elevaron los límites por IP del S2 solo en el banco.
- **`list_my_boards` cuenta miembros agrupando toda `board_members`**: con muchos más
  datos la consulta crece; candidata a *Increase efficiency*.
- **Cascada con `max_fails=1`** bajo sobrecarga extrema: con esperas > 60 s el `gateway`
  aparta réplicas sanas. Alternativas: `max_fails` mayor, *Bound queue sizes* en el
  `gateway` (rechazo temprano con 503) o *Limit event response* antes de llegar a 60 s.
