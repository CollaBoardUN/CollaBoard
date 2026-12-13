# P4 · Curva de rodilla de `GET /api/boards` (Load Balancer + lecturas en el standby)

Banco k6 que construye la curva de rendimiento del sistema integrado del P4 y ubica su
**rodilla**, con la misma metodología del laboratorio 6 (carga cerrada con pausa de 1 s),
para demostrar dos tácticas de rendimiento sobre `collaboration-api`:

1. **P1 · Load Balancer** (ADR 0022): `collaboration-api` ×3 tras el `gateway` (`least_conn`).
2. **Lecturas en el standby de R1** (*Maintain multiple copies of data*): los `GET` se
   reparten entre el primario `board-db` y el hot standby `board-db-replica` de R1.

## 1. Qué se mide

- **Camino completo:** k6 → `reverse-proxy` (TLS 1.3, red `edge`) → `gateway` (balanceador)
  → `collaboration-api` (3 réplicas) → `board-db` (y `board-db-replica` en A2).
- **Funcionalidad:** `GET /api/boards` con JWT (listar los tableros del usuario). 10 usuarios
  de prueba con 10 tableros cada uno; cada VU usa uno de ellos.
- **Carga cerrada:** cada VU repite *petición → `sleep(1 s)`*. Con N VUs se ofrecen como
  máximo N / (R + 1 s) req/s (ley de Little): el throughput crece con N hasta que el cuello
  de botella se satura. La campaña P1 usó carga sin pausa y por eso no mostraba rodilla
  (10 VUs ya saturaban una réplica).
- **Niveles (fase A):** 1, 50, 100, 200, 300, 400, 500, 600, 800, 1000, 1500 y 2000 VUs.
  Cada nivel: rampa 15 s → estabilización 15 s → **ventana medida de 60 s** → pausa 20 s.
  Antes de la campaña, calentamiento de 20 VUs.
- **Ventana medida:** solo cuentan las respuestas que **terminan** dentro de la ventana; así
  X = respuestas / 60 s no se infla con peticiones en curso al principio o al final.
- **Monitoreo con marca de tiempo** (medias solo dentro de la ventana): `docker stats` de
  todos los contenedores cada ~2 s (incluido el propio k6) y conexiones de cada nodo
  PostgreSQL por estado (`pg_stat_activity`) cada segundo. Al terminar cada nivel se leen
  los logs: reparto por réplica y códigos en el `gateway`, y errores conocidos
  (`QueuePool limit`, `upstream timed out`, `no live upstreams`, `worker_connections`…).
- **Criterio de rodilla (lab 6):** menor nivel cuyo throughput alcanza ≥ 95 % del máximo
  observado; se confirma con el salto de latencia y con la CPU del cuello de botella.
  **Cuello de botella:** el contenedor con más CPU media en los niveles saturados.

## 2. Entorno y ajustes

| Elemento | Detalle |
|---|---|
| Equipo | Un solo PC (generador y sistema): 16 hilos, Docker Desktop con WSL2 limitado a 12 GB |
| Cuotas | 1 CPU por contenedor en `collaboration-api` (cada réplica), `gateway`, `reverse-proxy`, `board-db` y `board-db-replica`; k6 con 4 CPU. Las mismas cuotas del P3, del lab 6 y de la campaña P1: los resultados son comparables y la mejora se mide con la misma CPU por nodo |
| Rate limit | `RATE_LIMIT_API` elevado (banco P1) y `LIMIT_CONN_PER_IP=65000` (máximo de nginx): toda la carga sale de una sola IP; sin esto se mediría el límite de S2 y no el sistema. En producción se mantienen los valores de S2 |
| Timeouts | k6 espera 120 s (por encima de los 60 s del sistema), para que un cuelgue lo reporte el sistema con su código |
| R1 | Proyecto `p4r1rodilla`: standby clonado con `pg_basebackup`, `synchronous_standby_names='FIRST 1 (board_standby)'` y `synchronous_commit=remote_apply` (mismos pasos SQL que `reliability-tests/r1_replication_failover.py`) |
| Datos | Idénticos en A0, A1 y A2: 275 tableros y 699 miembros (`pg_dump`/`pg_restore` de `board-db` y `user-db` del banco `p4lb`) |

## 3. Campañas

| Etiqueta | Stack | Lecturas | Para qué |
|---|---|---|---|
| `N1-r1-1-replica` | P1 + R1 (`p4r1rodilla`), **1 réplica** | primario | Arquitectura previa (sin Load Balancer) |
| `A0-p4lb` | P1 (`p4lb`), sin R1 | primario | Curva del sistema con Load Balancer |
| `A1-r1-sin-lecturas` | P1 + R1 (`p4r1rodilla`) | primario | Línea base del A/B (sistema antes de la táctica) |
| `A2-r1-con-lecturas` | P1 + R1 + `docker-compose.read-replicas.yml` | primario + standby | Sistema con la táctica |
| `B-r1-con-lecturas` | igual que A2 | primario + standby | Fase B: 3 000 → 16 000 VUs, hasta que aparecen errores |
| `AB-r1-con-lecturas` | A2 + B concatenadas | primario + standby | Curva completa 1 → 16 000 VUs |
| `failover-lecturas/` | igual que A2 | primario + standby | Failover de R1 con carga de lectura y escritura |

Entre A1 y A2 solo se recrea `collaboration-api` con el overlay; la base de datos no se toca.
`descartadas/` guarda una A1 con la BD casi vacía y la explicación de por qué no sirve.

## 4. Resultados

| Escenario | Rodilla | X máx. | Prom. / p95 a 400 VUs | Cuello de botella |
|---|---|---|---|---|
| 1 réplica (`N1`) | 300 VUs · 160 req/s | 168 req/s | 1 487 / 1 962 ms | API 100 % (BD 42 %) |
| 3 réplicas (`A1`) | 500 VUs · 366 req/s | 379 req/s | 210 / 530 ms | primario 100 % (standby 1 %) |
| 3 réplicas + lecturas en el standby (`A2`) | 400 VUs · 384 req/s | 391 req/s | 40 / 197 ms | API 101 % (primario 81 %, standby 77 %) |

- **Load Balancer:** X máx. ×2,3 (168 → 379 req/s); el cuello de botella pasa a la BD.
- **Lecturas en el standby:** a 400 VUs, X +16 %, latencia promedio −81 %, p95 −63 %; el
  primario baja de 95 % a 40 % de CPU. El cuello de botella vuelve a la API.
- **Fase B:** 0 % de errores hasta **14 000 VUs**; a 16 000 VUs, 54 % de errores (502 por
  `no live upstreams` tras esperas > 60 s y `max_fails=1`).
- **Failover de R1:** 0 de 5 531 lecturas fallidas; las escrituras fallan hasta la
  promoción (RTO de escritura 16,2 s con 10 s de espera deliberada).
- Todas las fases A sin errores; R = N/X − 1 s se cumple en saturación (ley de Little).

Figuras: `resultados/graficas/comparacion-p1-lecturas.png` (3 curvas),
`resultados/graficas/comparacion-lecturas.png` (A/B), `resultados/<etiqueta>/graficas/`,
`resultados/failover-lecturas/*.png`. Análisis completo:
[`docs/p4/fragmentos/P1-curva-rodilla-lecturas.md`](../../docs/p4/fragmentos/P1-curva-rodilla-lecturas.md).

## 5. Archivos

| Archivo | Qué hace |
|---|---|
| `k6/rodilla_boards.js` | Escenario k6 (rampa, ventana medida, desglose de códigos y errores de k6) |
| `campana_rodilla.py` | Corre una fase y muestrea CPU, conexiones y logs (`--etiqueta`, `--proyecto`, `--r1`, `--lecturas`) |
| `analizar_rodilla.py` | Tabla, rodilla, cuello de botella, Little y gráficas de una campaña |
| `comparar_rodilla.py` | Figura y tabla comparativa de hasta tres campañas |
| `failover_lecturas.py` | Failover de R1 con lectores y un escritor (destructivo; solo `p4r1rodilla`) |
| `ab_lecturas.sh` | A/B completo A1 → A2 sobre el mismo stack |
| `compose.rodilla.yml`, `compose.rodilla-r1.yml` | Overrides del banco (no tocan los archivos del sistema) |

## 6. Cómo reproducir

```bash
# A0 (banco P1)
python rendimiento/rodilla/campana_rodilla.py --levantar --fase A --etiqueta A0-p4lb
python rendimiento/rodilla/analizar_rodilla.py A0-p4lb

# A1/A2: stack p4r1rodilla con R1 síncrono y datos de A0 restaurados (sección 2), luego:
bash rendimiento/rodilla/ab_lecturas.sh

# N1: mismo stack, 1 réplica sin el overlay de lecturas
python rendimiento/rodilla/campana_rodilla.py --proyecto p4r1rodilla --r1 --replicas 1 \
  --fase A --etiqueta N1-r1-1-replica

# B: con la configuración de A2
python rendimiento/rodilla/campana_rodilla.py --proyecto p4r1rodilla --r1 --lecturas \
  --fase B --parar-si-error 0 --etiqueta B-r1-con-lecturas
# nivel intermedio añadido tras el quiebre a 16 000 VUs
python rendimiento/rodilla/campana_rodilla.py --proyecto p4r1rodilla --r1 --lecturas \
  --fase B --vus 14000 --pausa 30 --etiqueta B-r1-con-lecturas

# Failover (al final: deja board-db detenido y el standby promovido)
python rendimiento/rodilla/failover_lecturas.py --confirmo-laboratorio
```
