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

**Resumen en cifras.**

| Medida | Resultado |
|---|---|
| Máximo de usuarios concurrentes probado | **16 000 VUs** |
| Último nivel sin ningún error | **14 000 VUs** (0 errores en 82 886 respuestas del nivel) |
| Primer nivel con errores | **16 000 VUs**: 54 % de errores (46 241 × 502 y 3 × 500 en la ventana medida) |
| Rodilla: 1 réplica → 3 réplicas → 3 réplicas + standby | 300 VUs · 160 req/s → 500 VUs · 366 req/s → **400 VUs · 384 req/s** |
| Throughput máximo: 1 réplica → 3 réplicas → 3 réplicas + standby | 168 → 379 → **391 req/s** (×2,33) |
| Latencia promedio a 400 VUs: 1 réplica → 3 réplicas → 3 réplicas + standby | 1 487 ms → 210 ms → **40 ms** (−97 %) |
| Errores de 1 a 2 000 VUs en las tres configuraciones | **0** |
| Peticiones atendidas en total (campañas A0, N1, A1, A2 y B) | ≈ 1,58 millones |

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

**Comparación por nivel de carga (fase A, 1 → 2 000 VUs).** Throughput de respuestas
correctas, latencia promedio y p95 en la ventana medida de 60 s. Ninguna configuración tuvo
errores en estos niveles.

| VUs | 1 réplica: X · prom. · p95 | 3 réplicas: X · prom. · p95 | 3 réplicas + standby: X · prom. · p95 |
|---:|---|---|---|
| 1 | 1 req/s · 7 ms · 9 ms | 1 req/s · 7 ms · 8 ms | 1 req/s · 8 ms · 9 ms |
| 50 | 49 req/s · 10 ms · 19 ms | 50 req/s · 7 ms · 9 ms | 50 req/s · 7 ms · 8 ms |
| 100 | 96 req/s · 36 ms · 143 ms | 99 req/s · 7 ms · 10 ms | 99 req/s · 6 ms · 9 ms |
| 200 | 156 req/s · 280 ms · 766 ms | 199 req/s · 7 ms · 11 ms | 199 req/s · 7 ms · 11 ms |
| 300 | **160 req/s · 875 ms · 1 236 ms** ← rodilla | 297 req/s · 9 ms · 19 ms | 296 req/s · 12 ms · 30 ms |
| 400 | 160 req/s · 1 487 ms · 1 962 ms | 331 req/s · 210 ms · 530 ms | **384 req/s · 40 ms · 197 ms** ← rodilla |
| 500 | 168 req/s · 1 927 ms · 2 345 ms | **366 req/s · 365 ms · 681 ms** ← rodilla | 391 req/s · 282 ms · 650 ms |
| 600 | 157 req/s · 2 777 ms · 3 613 ms | 379 req/s · 586 ms · 897 ms | 380 req/s · 574 ms · 909 ms |
| 800 | 162 req/s · 3 928 ms · 4 486 ms | 364 req/s · 1 202 ms · 1 589 ms | 347 req/s · 1 295 ms · 1 836 ms |
| 1 000 | 156 req/s · 5 453 ms · 6 066 ms | 360 req/s · 1 777 ms · 2 291 ms | 355 req/s · 1 828 ms · 2 481 ms |
| 1 500 | 150 req/s · 9 189 ms · 9 987 ms | 356 req/s · 3 196 ms · 3 837 ms | 371 req/s · 3 076 ms · 3 636 ms |
| 2 000 | 145 req/s · 13,4 s · 14,5 s | 369 req/s · 4 522 ms · 5 050 ms | 342 req/s · 4 791 ms · 5 746 ms |

Con 1 réplica la latencia ya se dispara a 100 VUs (p95 de 143 ms frente a 9–10 ms con 3
réplicas) y el throughput no pasa de 168 req/s. Con 3 réplicas el sistema sigue lineal
(X ≈ N/1 s, latencia ≈ 7–12 ms) hasta 300 VUs. Entre 400 y 500 VUs, las lecturas en el
standby dan más throughput con mucha menos latencia; por encima de 600 VUs las dos
configuraciones de 3 réplicas están saturadas y la latencia sigue R = N/X − 1 s.

**CPU media por nivel** (API = media por réplica; 100 % = 1 CPU):

| VUs | 1 réplica: API · primario | 3 réplicas: API · primario · standby | 3 réplicas + standby: API · primario · standby |
|---:|---|---|---|
| 1 | 6 % · 8 % | 6 % · 8 % · 5 % | 6 % · 8 % · 4 % |
| 50 | 27 % · 14 % | 14 % · 15 % · 0 % | 13 % · 11 % · 4 % |
| 100 | 51 % · 21 % | 21 % · 22 % · 5 % | 20 % · 14 % · 12 % |
| 200 | 89 % · 39 % | 33 % · 35 % · 0 % | 34 % · 21 % · 15 % |
| 300 | 100 % · 47 % | 46 % · 49 % · 1 % | 53 % · 31 % · 24 % |
| 400 | 100 % · 45 % | 86 % · 95 % · 6 % | 74 % · 40 % · 33 % |
| 500 | 100 % · 44 % | 86 % · 104 % · 6 % | 96 % · 70 % · 70 % |
| 600 | 100 % · 45 % | 85 % · 100 % · 2 % | 102 % · 92 % · 85 % |
| 800 | 101 % · 38 % | 86 % · 103 % · 0 % | 102 % · 78 % · 79 % |
| 1 000 | 100 % · 45 % | 84 % · 102 % · 1 % | 102 % · 85 % · 76 % |
| 1 500 | 100 % · 40 % | 82 % · 101 % · 2 % | 102 % · 90 % · 84 % |
| 2 000 | 100 % · 38 % | 87 % · 96 % · 0 % | 102 % · 72 % · 69 % |

La tabla muestra el desplazamiento del cuello de botella: con 1 réplica la API llega al
100 % a 300 VUs con la BD por debajo del 50 %; con 3 réplicas el primario llega al 100 %
a 500 VUs mientras el standby no pasa del 6 %; con las lecturas repartidas el primario y
el standby se reparten el trabajo (70 % / 70 % a 500 VUs) y la API vuelve a ser la que
llega al 100 %.

**Resumen por configuración.**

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

**Fase B: subir los VUs hasta que aparecen errores.** Misma configuración que A2 (3
réplicas + lecturas en el standby). Cada nivel: rampa de 60 s, estabilización de 60 s y
**ventana medida de 240 s** (por eso hay más respuestas por nivel que en la fase A). Se
incluyen los últimos niveles de A2 para ver la continuidad. El nivel de 14 000 VUs se
añadió después de ver el quiebre a 16 000, para acotar dónde empiezan los errores.

| VUs | X correctas (req/s) | Prom. | p95 | p99 | Máx. | Respuestas en la ventana | Errores | CPU API · primario · standby · reverse-proxy |
|---:|---:|---:|---:|---:|---:|---|---:|---|
| 1 000 | 355 | 1 828 ms | 2 481 ms | 2 740 ms | 3 164 ms | 200: 21 272 | 0 % | 102 % · 85 % · 76 % · 23 % |
| 1 500 | 371 | 3 076 ms | 3 636 ms | 4 027 ms | 4 603 ms | 200: 22 288 | 0 % | 102 % · 90 % · 84 % · 21 % |
| 2 000 | 342 | 4 791 ms | 5 746 ms | 6 300 ms | 6 459 ms | 200: 20 518 | 0 % | 102 % · 72 % · 69 % · 22 % |
| 3 000 | 383 | 6 888 ms | 7 577 ms | 8 254 ms | 9 060 ms | 200: 68 960 | 0 % | 102 % · 75 % · 70 % · 22 % |
| 5 000 | 363 | 12,7 s | 14,0 s | 15,3 s | 16,7 s | 200: 65 398 | 0 % | 102 % · 63 % · 58 % · 21 % |
| 8 000 | 323 | 23,3 s | 26,6 s | 27,6 s | 30,3 s | 200: 58 183 | 0 % | 102 % · 58 % · 53 % · 21 % |
| 12 000 | 286 | 41,4 s | 43,1 s | 45,4 s | 49,3 s | 200: 51 462 | 0 % | 100 % · 60 % · 59 % · 44 % |
| 14 000 | 298 | 45,9 s | 48,7 s | 49,9 s | 58,0 s | 200: 53 667 | 0 % | 102 % · 65 % · 62 % · 32 % |
| 16 000 | 219 | 33,9 s | 63,0 s | 65,3 s | 75,2 s | 200: 39 470 · 500: 3 · 502: 46 241 | 54,0 % | 96 % · 60 % · 47 % · 76 % |

**Cuándo y por qué aparecen los fallos.**

- **Hasta 14 000 VUs no hay un solo error** en todo el nivel (ni en la rampa ni en la
  ventana): el sistema no rechaza a nadie, solo hace esperar. La latencia sigue la ley de
  Little con R = N/X − 1 s: a 14 000 VUs, 14 000 / 298 − 1 = 46,0 s esperados frente a
  45,9 s medidos.
- **El límite lo pone el tiempo de espera del sistema, no la capacidad.** El `gateway` y
  el `reverse-proxy` esperan como máximo 60 s una respuesta (`proxy_read_timeout`). A
  14 000 VUs la petición más lenta tardó **58,0 s**, justo por debajo del límite; a 16 000
  VUs el p95 ya es de **63 s**.
- **A 16 000 VUs aparece el fallo en cascada.** Las peticiones que pasan de 60 s se cortan
  (`upstream timed out`: 11 477 en el `gateway` y 5 288 en el `reverse-proxy`). Con
  `max_fails=1`, cada corte aparta la réplica 5 s; con las tres apartadas, el `gateway`
  responde 502 de inmediato (`no live upstreams`: 23 211). Por eso X total sube a 476 req/s
  mientras las correctas caen a 219 req/s, y la latencia promedio *baja* a 33,9 s: los 502
  son respuestas rápidas. 3 respuestas fueron 500 por `connect_timeout` de PostgreSQL con
  la CPU agotada.
- **97 % de los errores ocurrieron con la carga ya estable** (46 241 de 47 777 respuestas
  502 del nivel, dentro de la ventana); el resto, durante la rampa y la estabilización.
- **No falló ningún contenedor:** sin reinicios ni falta de memoria. El `reverse-proxy`
  subió al 76 % de CPU y a 513 MiB (límite 512 MiB) con 16 000 conexiones TLS abiertas.
- **Estimación del límite sin errores.** A 14 000 VUs el máximo fue 1,26 veces el
  promedio; con ese mismo margen, la petición más lenta llega a 60 s cuando el promedio
  ronda los 47,5 s, es decir con N ≈ 298 × (47,5 + 1) ≈ **14 500 VUs**. El primer error
  aparece, por tanto, entre 14 000 (medido sin errores) y ≈ 14 500 VUs (estimado).

En los niveles de 5 000 a 14 000 VUs el access log del `gateway` registra códigos 499: son
las peticiones en curso que k6 cierra al terminar cada nivel, fuera de la ventana medida.
k6 no las cuenta como respuestas y no son errores del sistema.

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
