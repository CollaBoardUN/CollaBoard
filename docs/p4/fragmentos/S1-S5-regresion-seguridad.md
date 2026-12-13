# 4.1 Security · Re-verificación de S1–S5 sobre la arquitectura del P4

> **Para quien ensambla `p4_1e.md`:** este fragmento cubre la sección **4.1 Security**.
> El enunciado pide: *"Security scenarios of Prototype 3 must be ensured again during
> the architectural redesign to be carried out for reliability."*
> - Escenarios, tácticas y patrones de seguridad **no cambian** respecto al P3: copiar
>   §4.1.1 (tabla de escenarios), §4.1.2 (tácticas) y §4.1.3 (patrones) de
>   [`docs/p3/informe/p3_1e_actualizado.md`](../../p3/informe/p3_1e_actualizado.md).
> - Lo nuevo del P4 es lo de este fragmento: qué cambios del rediseño podían romper cada
>   escenario y la re-verificación sobre la arquitectura final (§2–§5).
>
> Responsable: Juan Sebastián Leguizamón (P1 + regresión S1–S5).

## 1. Escenarios del P3 que se re-verifican

| # | Escenario | Fuente y estímulo | Medida exigida |
|---|---|---|---|
| S1 | Secure Channel | Atacante en la misma red captura el tráfico | 0 secretos legibles; solo TLS 1.2/1.3; HTTP solo redirige |
| S2 | Reverse Proxy endurecido | Atacante anónimo ataca el borde (rutas internas, cabeceras falsas, métodos, ráfagas) | 41/41 ataques del catálogo bloqueados o normalizados |
| S3 | Network Segmentation | Contenedor comprometido intenta moverse lateralmente o salir a Internet | 100 % de caminos prohibidos bloqueados, 0 egreso |
| S4 | Sesión JWT + refresh rotatorio | Atacante reutiliza un refresh o un JWT tras el logout | Reutilización y JWT manipulado rechazados (401) |
| S5 | RBAC + Authorizer (PDP/PEP) | Usuario intenta acciones por encima de su rol o tras ser expulsado | 144/144 celdas rol × operación correctas; revocación ≤ 5 s |

## 2. Qué cambió en el P4 y qué escenario podía afectar

| Cambio del P4 | Riesgo para la seguridad | Escenario que lo comprueba |
|---|---|---|
| **P1** `collaboration-api` ×3 tras el balanceador del `gateway` | Réplicas en redes distintas a las de la instancia única; PDP con estado inconsistente entre réplicas | S3 (mismas redes `app` y `net-board`), S5 (PDP sin estado: el rol se lee de `board-db` en cada decisión) |
| **R1** réplica `board-db-replica` (Hot Spare, streaming síncrono) | Un almacén nuevo alcanzable desde otras zonas o con salida a Internet | S3, topología `p4` (§4) |
| **R2** resolución DNS dinámica en `reverse-proxy` y `gateway` | Que el borde reenvíe a destinos no declarados | S2 (lista blanca de rutas, rechazos sin upstream `us=-`) |
| **R3** replica set MongoDB `rs0` (3 nodos) | Nodos de datos nuevos alcanzables desde APIs ajenas o con salida a Internet | S3, topologías `r3` y `p4` (§4) |
| **R4** Circuit Breaker PEP↔PDP con modo degradado | Que la degradación conceda permisos (fail-open) | S5 (matriz 144/144, revocación en vivo); además `reliability-tests/r4_circuit_breaker.py` |
| **I1** rutas JSON Canvas / OpenAPI en el `gateway` | Rutas nuevas que abran caminos hacia rutas internas | S2 (el catálogo completo sigue bloqueado con las rutas nuevas en la lista blanca) |

## 3. Método

Un solo script corre los cinco verificadores del P3 sin modificar sus criterios:
[`scripts/verify_p4_security.py`](../../../scripts/verify_p4_security.py).

- Configuración normal (sin el override del banco de rendimiento, que relaja los
  límites de tasa) y `collaboration-api` escalado a **3 réplicas**.
- Orden igual al de la CI: S5 (en proceso), S1, S3, S4 y S2 al final (su ráfaga agota
  unos segundos la zona de límite del borde).
- S3 se corre con la topología levantada (`--topologia auto`): `p3`, `r3` o `p4`.

Se verificaron **dos configuraciones** del código integrado en `main` (`f1fc08f`, 12-dic-2026; los resúmenes generados dicen `p4/p1-load-balancer@f1fc08f` porque esa rama apuntaba al mismo commit):

| Configuración | Qué levanta | Comando |
|---|---|---|
| **A. Compose por defecto** | 17 servicios + `collaboration-api` ×3: P1, P2, R2, R4 e I1 activos | `python scripts/verify_p4_security.py --levantar` |
| **B. Arquitectura completa** | A + R1 (`r1/compose.replication.yml`, réplica en `streaming\|sync`, `remote_apply`) + R3 (`docker-compose.r3.yml`, `rs0` con 1 PRIMARY y 2 SECONDARY) | Ver §6 |

## 4. Resultados

| Escenario | Comprobación | A. Compose por defecto | B. Arquitectura completa (R1 + R3) |
|---|---|:-:|:-:|
| S1 | Secure Channel (TLS 1.3, HSTS, captura sin secretos) | **12/12 OK** | **12/12 OK** |
| S2 | Reverse Proxy (41/41 ataques, 5/5 controles, 28/28 rechazos sin upstream) | **46/46 OK** | **46/46 OK** |
| S3 | Segmentación de red (zonas, movimiento lateral, egreso, topología) | **43/43 OK** | **46/46 OK** |
| S4 | Sesión JWT y refresh rotatorio | **10/10 OK** | **10/10 OK** |
| S5 | RBAC + Authorizer (11 comprobaciones, matriz de 144 celdas) | **11/11 OK** | **11/11 OK** |
| | **Total** | **122/122 OK** | **125/125 OK** |

Detalle por escenario (configuración A; B da lo mismo salvo lo indicado):

- **S1:** HTTP redirige a HTTPS (301); TLS 1.3 y 1.2 negociados, TLS 1.0 y 1.1
  rechazados; HSTS presente; cookie de sesión `Secure; HttpOnly; SameSite=lax`; WebSocket
  de Pixels y Chat por `wss://`; captura de una sesión completa con **0 secretos
  legibles** (correo, contraseña, JWT y mensaje de chat).
- **S2:** 41/41 ataques del catálogo bloqueados o normalizados, 5/5 controles de tráfico
  legítimo y 28/28 rechazos resueltos en el borde sin llegar a un servicio (`us=-` en el
  access log). Solo `reverse-proxy` publica puertos (8088 y 8443).
- **S3:** 24/24 pares permitidos alcanzan su destino, 51/51 accesos laterales a datos y
  broker bloqueados, 10/10 accesos de `message-worker` a la zona `app` bloqueados, 15/15
  contenedores internos sin salida a Internet y todas las redes `internal: true`.
  En B: con la topología `p4`, 29/29 pares permitidos (incluye `collaboration-api` → `board-db-replica` y `chat-api`/`pixels-api` → `mongo-node-2/3`), 76/76 accesos laterales bloqueados (los nodos nuevos son inalcanzables desde las demás APIs, el `gateway` y `web-ssr`), 10/10 de `message-worker` bloqueados, 18/18 contenedores internos sin salida a Internet (incluidos los 3 nodos nuevos) y membresía exacta de `net-board` (3 servicios) y `net-mongo` (5 servicios).
- **S4:** refresh de un solo uso, reutilización rechazada (401) con revocación de toda la
  familia, logout que invalida el refresh, JWT manipulado y `alg=none` rechazados.
- **S5:** 144/144 celdas de la matriz rol × operación correctas; degradación
  editor → viewer y expulsión cierran el WebSocket abierto (`4403`) en 0,28 s (≤ 5 s);
  la caché del PEP reduce las llamadas al PDP de 20/20 a 1/20 (−95 %).

## 5. Hallazgo durante la re-verificación y corrección

En la configuración B, la primera corrida de S3 dio **41/43** (la evidencia final la sobrescribió; los dos FAIL fueron `net-board sobran=[…-board-db-replica-1]` y `net-mongo sobran=[…-mongo-node-2-1, …-mongo-node-3-1]`): las redes `net-board` y
`net-mongo` tenían miembros que la prueba no esperaba (`board-db-replica`,
`mongo-node-2`, `mongo-node-3`). No era una brecha: las redes seguían siendo internas y
los nodos estaban donde el diseño los pone. Era la **matriz esperada de S3, escrita para
el P3**, que no conocía los almacenes nuevos y, por tanto, tampoco comprobaba quién
podía alcanzarlos.

Corrección: S3 ganó la topología `p4` (R1 + R3), sobre la `r3` que ya había añadido
R3. Los nodos nuevos se tratan como cualquier almacén:

- `board-db-replica:5432` solo desde `collaboration-api` (libpq multi-host elige el
  primario); `mongo-node-2/3:27017` solo desde `chat-api` y `pixels-api`.
- Desde las demás APIs, el `gateway` y `web-ssr`: conexión bloqueada.
- Sin salida a Internet desde los nodos nuevos.
- Membresía exacta de `net-board` y `net-mongo`, comparada por servicio de Compose: las 3
  réplicas de `collaboration-api` cuentan como un servicio y cualquier contenedor ajeno al
  diseño hace fallar la prueba.

`verify_p4_security.py` detecta qué topología está levantada y se la pasa a S3. Con
el Compose por defecto el comportamiento es idéntico al del P3.

## 6. Cómo reproducir

```bash
# A. Compose por defecto (igual que el job "Seguridad P4" de la CI)
python scripts/verify_p4_security.py --levantar --bajar

# B. Arquitectura completa (R1 + R3). La réplica de R1 necesita preparar el primario
#    con el script de R1, que exige un proyecto cuyo nombre empiece por p4r1.
export COMPOSE_PROJECT_NAME=p4r1sec COMPOSE_PATH_SEPARATOR=:
export COMPOSE_FILE=docker-compose.yml:notifications-module/compose.gateway.yml:r1/compose.replication.yml:docker-compose.r3.yml
docker compose up -d --build --wait board-db
python reliability-tests/r1_replication_failover.py prepare-primary
python reliability-tests/r1_replication_failover.py start-standby
python reliability-tests/r1_replication_failover.py enable-sync
docker compose up -d --build --wait --scale collaboration-api=3
python scripts/verify_p4_security.py --project p4r1sec \
  --evidence docs/p4/evidencia/seguridad/arquitectura-completa-r1-r3
```

## 7. Evidencia

| Configuración | Carpeta |
|---|---|
| A. Compose por defecto | [`docs/p4/evidencia/seguridad/`](../evidencia/seguridad/) (`resumen.md`, `resumen.json`, `s1/`–`s5/`, `sN-salida.txt`) |
| B. Arquitectura completa | [`docs/p4/evidencia/seguridad/arquitectura-completa-r1-r3/`](../evidencia/seguridad/arquitectura-completa-r1-r3/) (mismos archivos + `r1-preparacion/` con el estado `streaming\|sync` de la réplica) |

## 8. Limitaciones

- La CI (`.github/workflows/p4-regression.yml`) corre la configuración A. La B se corrió
  en local (Docker Desktop, Windows 11) porque R1 necesita los pasos de preparación del
  primario.
- R1 y R3 son overlays de Compose: el `docker compose up` normal no los levanta.
- S5 se corre **en proceso**, igual que en el P3 y en la CI: carga el PDP y los PEPs
  reales en memoria (SQLite) y ejecuta las 144 celdas y la revocación por WebSocket ahí.
  Verifica el código de autorización, que el P4 no cambió salvo el Circuit Breaker de R4;
  no recorre el stack desplegado (la opción `--mode live` existe en el script pero no
  está implementada). Por eso S5 da el mismo resultado en A y en B.

## 9. Preguntas probables en la sustentación

- **¿Cómo saben que la confiabilidad no rompió la seguridad?** Los mismos cinco
  verificadores del P3, sin cambiar sus criterios, sobre la arquitectura final: 122/122 en
  la configuración por defecto y **125/125 OK** con R1 y R3.
- **¿El modo degradado de R4 abre permisos?** No: solo degrada a lectura a quien ya tenía
  una decisión positiva reciente y rechaza toda mutación. S5 sigue dando 144/144.
- **¿Los nodos nuevos de R1 y R3 son una superficie de ataque?** Están en redes internas
  propias de su dominio (`net-board`, `net-mongo`), sin puertos publicados y sin salida a
  Internet. S3 lo prueba nodo por nodo (§5).
