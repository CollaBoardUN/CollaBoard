# ADR 0027 — Lecturas de `collaboration-api` repartidas entre el primario y el standby de R1

- **Estado:** Aceptado
- **Fecha:** 2026-12-13
- **Autor:** Juan Sebastián Leguizamón Silva (rendimiento · Prototipo 4, continuación de P1)
- **Relacionado con:** ADR 0022 (Load Balancer · P1), ADR 0025 (Replication `board-db` · R1)

---

## 1. Contexto y problema

Con el Load Balancer de P1 (`collaboration-api` ×3 tras el `gateway`), la curva de rodilla
de `GET /api/boards` (`rendimiento/rodilla/`, carga cerrada con pausa de 1 s y 1 CPU por
contenedor) mostró que **el cuello de botella dejó de ser la API y pasó a `board-db`**:

| Campaña (mismos datos: 275 tableros, 699 miembros) | Rodilla | X máx. | CPU en saturación |
|---|---|---|---|
| `N1-r1-1-replica` (1 réplica, como en el P3) | 300 VUs · 160 req/s | 168 req/s | réplica **100 %**, `board-db` 42 % |
| `A0-p4lb` (P1, sin R1) | 400 VUs · 362 req/s | 362 req/s | `board-db` **100 %**, réplicas 80 % |
| `A1-r1-sin-lecturas` (P1 + R1) | 500 VUs · 366 req/s | 379 req/s | primario **100 %**, réplicas 85 %, standby 1 % |

Un único primario PostgreSQL atiende todas las consultas, mientras el hot standby de R1
(`board-db-replica`, `hot_standby=on`) **solo replica WAL y está ocioso**: R1 lo
dimensionó para disponibilidad (*Hot/Warm Spare*, RPO 0 y RTO ≤ 15 s), no para atender
tráfico. Agregar réplicas de la API ya no sube el techo: todas esperan al mismo primario.

## 2. Decisión

Aplicar la táctica ***Maintain multiple copies of data*** (Bass, *Manage resources*):
las lecturas de `collaboration-api` se reparten entre el primario y el standby de R1;
las escrituras siguen yendo solo al primario.

- **Dos pools en `colaboracion-module/app/database.py`.** El de escritura conserva la
  selección de primario de R1 (`target_session_attrs=read-write`). El de lectura usa los
  hosts `board-db,board-db-replica` con `load_balance_hosts=random` (libpq ≥ 16; la imagen
  trae libpq 18) y `target_session_attrs=any`: cada conexión nueva cae al azar en uno de
  los dos nodos y, si uno no responde, libpq prueba el otro.
- **Ruteo por método HTTP.** `get_db(request)` entrega una sesión del pool de lectura a
  `GET`/`HEAD` y del pool de escritura al resto. Como la dependencia se resuelve una vez
  por petición, el endpoint y sus dependencias de permisos (S5) comparten la sesión.
- **Ningún `GET` escribe.** `tests/test_read_replicas.py` sirve los GET con una sesión que
  falla ante cualquier escritura y recorre todas las rutas GET de la API (si alguien añade
  una nueva, el test obliga a cubrirla). En el standby, un GET que escribiera respondería 500.
- **Consistencia.** Con la replicación síncrona de R1 (`synchronous_commit=remote_apply`),
  un `COMMIT` confirmado ya está aplicado en el standby: un `GET` posterior lo ve aunque
  caiga en el standby (*read-your-writes* entre peticiones).
- **Activación por overlay** (`docker-compose.read-replicas.yml`, sobre
  `r1/compose.replication.yml`): `BOARD_DB_READ_REPLICAS_ENABLED=true`. Sin R1 o sin la
  variable, el pool de lectura **es** el de escritura (comportamiento idéntico al de P1).
- **Conexiones** (`max_connections = 100` por nodo, 3 réplicas): escritura 5 + 20 de
  overflow, lectura 10 + 15, outbox 2; threadpool de 20 hilos ≤ 25 en cada pool (la regla
  de P1: ningún hilo espera una conexión; el arranque falla si el pool de lectura es menor
  que el threadpool). Peor caso en el primario: 3 × (5 + 25 + 2) = 96 < 100.

## 3. Alternativas consideradas

| Alternativa | Por qué no |
|---|---|
| Más CPU para `board-db` (*Increase resources*) | Solo aprovisiona; en la nube cuesta más vCPU, mientras el standby de R1 ya se paga y está ocioso |
| Leer **solo** del standby | El standby (1 CPU) toparía en el mismo techo que el primario; repartir entre los dos usa ambos nodos |
| Caché de lecturas (Redis) | Componente nuevo, invalidación por cambios de membresía y riesgo de servir permisos viejos (S5) |
| Optimizar la consulta de `list_my_boards` (`member_count` agrupa toda `board_members`) | Complementaria (*Increase efficiency*); se deja como trabajo futuro |
| Proxy de lectura (Pgpool-II, HAProxy) | Otro componente y otro punto de fallo; libpq ya reparte y hace *failover* de hosts |

## 4. Consecuencias

### Positivas

- **El cuello de botella sale de la BD.** A/B sobre el mismo stack y los mismos datos
  (`A1-r1-sin-lecturas` → `A2-r1-con-lecturas`): a 400 VUs, throughput **331 → 384 req/s
  (+16 %)**, latencia promedio **210 → 40 ms (−81 %)**, p95 **530 → 197 ms (−63 %)**; la
  CPU del primario baja de 95 % a 40 % y el standby atiende el resto (33 %). En
  saturación el cuello de botella pasa a las réplicas de la API (101 %), con el primario
  al 81 % y el standby al 77 %.
- **El standby trabaja en lugar de esperar**, sin coste de infraestructura adicional.
- **0 errores** de 1 a 14 000 VUs en el escenario completo; el quiebre (16 000 VUs) no
  viene de la BD (ver `rendimiento/rodilla/README.md`).

### Compromisos

- **El throughput máximo casi no sube (379 → 391 req/s, +3 %)**: con 1 CPU por réplica,
  la API (~390 req/s) topa enseguida. La táctica rinde al combinarla con más capacidad
  de API (más réplicas de P1 o *Increase efficiency*).
- **Depende de la sincronía de R1.** Con replicación asíncrona habría lecturas atrasadas.
  Si el standby cae con `remote_apply`, las escrituras se bloquean (compromiso ya presente
  en R1).
- **Las lecturas sobreviven al failover de R1.** Con el primario detenido y antes de
  promover, el pool de lectura sigue respondiendo desde el standby: 0 de 5 531 `GET`
  fallidos (837 durante los 10,7 s sin primario); las escrituras fallan hasta la
  promoción, como en R1 (RTO de escritura 16,2 s con 10 s de espera deliberada).
  Evidencia: `rendimiento/rodilla/resultados/failover-lecturas/`.
- El reparto es aleatorio por conexión, no por petición: con pools pequeños el reparto
  puede desequilibrarse unos puntos.
