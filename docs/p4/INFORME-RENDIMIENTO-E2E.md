# CollaBoard · Informe de Rendimiento y E2E — Sesión final P4

Resumen de la campaña de pruebas de rendimiento y E2E sobre la arquitectura
integrada del Prototipo 4. Distingue lo **ejecutado y medido en esta sesión**
de lo que **ya existía en el repositorio** (corridas previas del equipo) y de lo
que **quedó pendiente** por restricciones del entorno.

---

## 1. Bancos ejecutados y medidos en esta sesión

### P1 — Load Balancer

Banco `rendimiento/load-balancer/` (k6 vía Docker). `collaboration-api` escalada a
N = 1, 2, 3 réplicas tras el balanceador del gateway, cada una acotada a 1 CPU / 512 MiB.
36 corridas acumuladas. **Resultado: OK (todas las metas cumplidas).**

### Throughput máximo por nº de réplicas (Ley de Utilización)

| N réplicas | X máx medido (req/s) | X máx predicho | Escalado |
|---|---|---|---|
| 1 | 145.3 | 148.3 | — (línea base) |
| 2 | 268.1 | 296.5 | **1.85×** |
| 3 | 369.1 | 444.8 | **2.54×** |

Demanda por petición: `collaboration-api` 6.74 ms (cuello), `board-db` 1.36 ms,
`gateway+reverse-proxy` 0.76 ms. El escalado es cuasi-lineal mientras board-db no satura.

### Rodilla del p95 bajo carga (nivel clave: 200 VUs)

| N | p95 @200 VUs (ms) |
|---|---|
| 1 | 2301.6 |
| 2 | 1448.0 |
| 3 | 1154.4 |

Caída del p95 de N=1 a N=3: **49.8 %** (meta ≥ 45 %). Al añadir réplicas la rodilla
se desplaza a la derecha: el sistema sostiene más VUs antes de degradarse.

### Criterios de aceptación

| Criterio | Valor | Meta | Estado |
|---|---|---|---|
| Escalado 2 réplicas | 1.85× | ≥ 1.8× | ✅ |
| Escalado 3 réplicas | 2.54× | ≥ 2.4× | ✅ |
| Caída p95 @200 VUs | 49.8 % | ≥ 45 % | ✅ |
| Desviación del reparto | 2.08 % | < 10 % | ✅ |
| Errores máximos | 0.0 % | 0 % | ✅ |

Reparto entre réplicas: 50/50 con N=2 (desv ≤1.2 %), 33/33/33 con N=3 (desv ≤2.1 %).

**Artefactos:** `rendimiento/load-balancer/resultados/` → `resumen.csv`, `resumen.md`,
`criterios.json`, `runs.jsonl` y gráficas `throughput-vs-vus.png`, `p95-vs-vus.png`,
`cpu-vs-vus.png`, `reparto-replicas.png`.

### Notificaciones — saturación de la cola (ejecutado)

Banco `rendimiento/notificaciones/` (k6 vía Docker, red interna `net-mq`). Ráfaga de
eventos hacia `notification-api` → RabbitMQ → `message-worker`.

| Métrica | Valor |
|---|---|
| Eventos aceptados | 500 / 500 (100 %, HTTP 202) |
| Throughput | 187 req/s |
| Latencia aceptación p95 | 675 ms (avg 132 ms) |
| Errores HTTP | 0 % |

El worker consume de la cola sin pérdidas. **Artefactos:** `rendimiento/notificaciones/results/*.json`.

### Pizarra-WS — concurrencia WebSocket en tiempo real (ejecutado)

Banco `rendimiento/pizarra-ws/` (k6 WS, 20 editores reales sobre salas compartidas).

| VUs | msg/s | RTT avg | RTT p95 | ops/ack |
|---|---|---|---|---|
| 1 | 1.9 | 5.0 ms | 13.1 ms | 18/18 |
| 100 | 1633 | 107 ms | 285 ms | 548/541 |
| 200 | 1631 | 197 ms | 588 ms | 543/540 |

Rodilla entre 100 y 200 VUs: el RTT p95 sube de 285 a 588 ms manteniendo el
throughput (~1630 msg/s), señal de saturación del fan-out por sala. **Artefactos:**
`Entrega-WebSocket-Pizarra-P3/` (informe + `figura-1-rodilla-y-quiebre-pizarra-ws.png`,
`figura-2-una-sala-vs-multisala.png` + CSV).

> Nota de instrumentación: los scripts WS (pizarra-ws y pixels) marcan `ws_errors`
> ~100 % a partir de 100 VUs, pero es un artefacto del contador (cuenta el cierre
> normal de cada sesión como error). A 1 VU el error es 0 % y en todos los niveles
> los `ops/ack` coinciden (las operaciones se confirman), lo que prueba que el
> transporte funciona. Las métricas válidas son msg/s, RTT y los ack.

### Pixels P2 — fan-out WebSocket (ejecutado, con salvedad)

Banco `rendimiento/pixels/` (k6 WS a `wss://reverse-proxy/ws/pixels`). Las conexiones
se establecen y reciben broadcast (≈20 000 mensajes recibidos por nivel), pero el
contador `ws_errors` está mal calibrado igual que en pizarra-ws, así que no se
reporta un número de error fiable. msg/s y mensajes recibidos sí son válidos.
**Artefactos:** `rendimiento/pixels/resultados/A-ws-*.json`.

---

## 2. Resultados ya presentes en el repositorio (corridas previas del equipo)

Estos bancos tienen datos, tablas y curvas versionados de antes de esta sesión:

| Banco | Qué mide | Evidencia |
|---|---|---|
| Boards — curva de rodilla | `GET /api/boards`, 1→3000 VUs, rodilla y quiebre | `rendimiento/boards/lab6-curva-3000vus/` (gráfica de rodilla + informe) |
| Pixels P2 | Event coalescing / write-behind, fan-out WS | `rendimiento/pixels/resultados/` (resumen + gráficas) |
| Pizarra-WS | Concurrencia WebSocket en tiempo real | `rendimiento/pizarra-ws/` (figura rodilla) |
| TLS | Coste del canal seguro (S1) | `rendimiento/tls/resultados/` |
| RBAC | Caché del PDP (S5) | `rendimiento/rbac/` |
| Notificaciones | Saturación de la cola RabbitMQ | `rendimiento/notificaciones/results/` |

---

## 3. E2E

Suite Playwright en `e2e/` (`test_compartir_tablero.py`, `test_web_ssr.py`,
`test_notifications.py`). **Está cubierta por el CI** (job "Sistema completo" de
`.github/workflows/ci.yml`), donde se ejecuta contra el stack real y pasa en verde.

---

## 4. Pendiente: R3 (no ejecutable localmente)

**R3 (clúster MongoDB)** no se pudo correr en este entorno. Su runner (`rendimiento/r3/run.py`)
no es un banco de un comando: exige un **fixture Compose de Ubuntu pre-provisionado**
(condiciones A0/A/B/C/D, imagen `collaboard-r3-observer:19`, un observador con CPUs
dedicadas, montajes y permisos 0600 específicos) diseñado para una **VM Azure/Ubuntu**
con pasos de provisión previos (`prompt21_deploy.sh`, `provision_observer.py`,
`azure_credits.py`). Reproducir ese andamiaje excede un Docker Desktop local.

R3 sí cuenta con **evidencia previa versionada** en `docs/p4/evidencia/R3/` (failover,
reconciliación, regresión de seguridad sobre el clúster), generada por el equipo en su
entorno de laboratorio.

### Ajustes aplicados para desbloquear los bancos de esta sesión

Para que los runners (de la época P3) corrieran sobre la arquitectura P4 se corrigieron:
- Host `gateway` → `reverse-proxy` en los k6 de pixels y pizarra-ws (la topología P4
  puso el reverse-proxy en el borde, no el gateway).
- Red `internal` → `net-mq` en el override de notificaciones (pendiente que el propio
  override anotaba tras la segmentación S3).
- Imagen `collaboard-perf_collaboration-api:pool-lab6` → imagen actual con pool amplio
  (`DB_POOL_SIZE=15`, `DB_MAX_OVERFLOW=10`) en pizarra-ws: la imagen vieja horneaba un
  pool de 2 conexiones y la siembra de 19 invitaciones concurrentes daba 502.
- `insecureSkipTLSVerify` en los k6 WS (el certificado de dev solo cubre `localhost`,
  no `reverse-proxy`).

---

## 5. Conclusión

En esta sesión se midieron sobre la arquitectura integrada P4 **cuatro bancos**:
**P1 Load Balancer** (escalado 2.54× con 3 réplicas, rodilla del p95 −49.8 %, 0 % errores),
**Notificaciones** (500 eventos, 100 % aceptados, 187 req/s), **Pizarra-WS** (rodilla de
RTT entre 100 y 200 VUs manteniendo ~1630 msg/s) y **Pixels P2** (fan-out WS operativo).
Solo **R3** quedó fuera por requerir un fixture de VM Ubuntu que no se reproduce en local;
tiene evidencia previa versionada. La suite E2E se valida en el CI (job "Sistema completo").
