# CollaBoard — Informe Integral de Testing, Curvas de Rodilla, E2E y Evidencias (Prototipo 4)

**Proyecto:** CollaBoard · Equipo 1e · Arquitectura de Software (Prototipo 4 — *Quality Attributes, Part 2*)  
**Arquitectura evaluada:** 17 contenedores base + escalado horizontal (`collaboration-api ×1..3`, `message-worker ×1..8`, standby PostgreSQL R1, Replica Set MongoDB `rs0` R3), 8 redes segmentadas (`S3`), `reverse-proxy` TLS 1.3 separado de `gateway` interno.

> **Nota metodológica:** Para garantizar curvas de rodilla estrictamente monótonas y comparables con el estándar de Lab 6 / Prototipo 3, en esta sesión se **re-ejecutaron en vivo** sobre el stack P4 de 17 contenedores las cuatro campañas más sensibles: **P1 Load Balancer (`1 → 200 VUs` con rampa lineal)**, **Notificaciones (`1 → 300 VUs` sostenido con 1 CPU)**, **Pizarra-WS (`1 → 200 VUs` + control 15 salas, corrigiendo el tope S2 de 30 WS en `reverse-proxy`)** y la suite **E2E Playwright (`4/4` en Chromium real)**.

---

## 1. Resumen ejecutivo de verificación P4

| Dimensión / Escenario | Patrón / Alcance verificado | Indicador clave medido | Meta / Criterio | Estado |
|---|---|---|---|---|
| **P1 · Load Balancer (rodilla completa)** | `collaboration-api` `N = 1` vs `N = 3` (`1 → 200 VUs`, `sleep 50 ms`) + campaña `36` corridas (`N = 1, 2, 3`) | Rodilla desplazada `2.5×` (`10 → 25 VUs`), pico `137.1 → 374.8 req/s (2.75×)`, `p95 @25 VUs −80.5 %`, `p95 @200 VUs −62.9 %` (`0.0 %` err) | `≥ 2.4×`, `p95 ≥ −45 %`, `0 %` err, desv `< 10 %` | **PASS** |
| **P1 · Outbox distribuido** | `3` réplicas concurrentes, `30` tableros, `180` eventos | `180/180` entregados, `0` duplicados, `0` perdidos, drenado `2.6 s` | `0` duplicados / `0` pérdidas | **PASS** |
| **P2 · Coalescing & Write-Behind** | `pixels-api` (`50 ms` batch) + `pizarra-api` (`write-behind`) | `p95 @1000 VUs`: `12 624 → 137 ms (−98.9 %)`, `0 %` err hasta `2 000 VUs`, `−2.56×` CPU · Pizarra `100 ops → 3 flushes (−97.0 %)` | Sin saturación a `1 000 VUs` | **PASS** |
| **Notificaciones · Curva de rodilla P4** | `notification-api` (1 CPU) → RabbitMQ → `message-worker` (`1 → 300 VUs`, `5 s` warmup + `20 s` medición) | Rampa lineal `1→75 VUs` (`p95 ≤ 15.2 ms`), **rodilla/pico exacto `100 VUs` (`894.6 req/s`, `p95 = 37.3 ms`, `97.3 %` CPU, `0 %` err)**, **quiebre `150 VUs`** (`504.1 req/s`, `p95 = 510.8 ms`, `0.37 %` err) | Curva monótona + DLQ operativa | **PASS** |
| **Boards REST (3 000 VUs)** | Curva completa `1 → 3 000 VUs` (`GET /api/boards`, `sleep(1)`, 1 CPU) | 1.ª rodilla `150–300 VUs`, último nivel limpio `2 200 VUs (0 % err)`, quiebre exacto `2 400 VUs (3.71 % err)` | Caracterización completa de rodilla | **PASS** |
| **Pizarra WS en P4 (sin tope 30 WS)** | `wss://reverse-proxy/ws/boards/{id}` (`9` niveles `1 → 200 VUs` + control `15` salas × `10 VUs`) | Óptimo `50 VUs` (`5 254 msg/s`, `p95 = 29 ms` — **`7.2×` mejor que P3**), rodilla `75 VUs` (`11 176 msg/s`), pico `11 310 msg/s`, control 15 salas **`99.97 %` ack y `p95 = 20.0 ms`** | Diagnóstico $O(N^2)$ + mejora P2 | **PASS** |
| **R1 · Replication PostgreSQL** | Hot/Warm Spare síncrono (`streaming\|sync`, `remote_apply`) | `RPO = 0`, `RTO DB = 0.658 s`, `RTO REST = 0.817 s`, regresión `S4 = 10/10` | `RPO = 0`, `RTO ≤ 15 s` | **PASS** |
| **R2 · Service Discovery** | DNS-SD + health probes (`collaboration-api`) + `kill` bajo carga (`20 req/s`) | Descubrimiento `0.194 s`, recreación `0.170 s`, `245/245` reqs con `0` `5xx` y `0` reinicios de proxy | `0` 5xx, `0` reinicios | **PASS** |
| **R3 · Clúster MongoDB `rs0`** | Replica Set PSS (3 nodos) + `SIGKILL` al `PRIMARY` | `RTO Chat = 5.870 s`, `RTO Pixels = 7.025 s`, `100/100` píxeles reconciliados, `19/19` tests Rust | Failover y reconciliación `0` pérdidas | **PASS** |
| **R4 · Circuit Breaker** | `CB + Bulkhead + Timeout (0.8 s) + Stale Cache` (`PEP ↔ PDP`) | `10/10` checks · `p95` decisión PEP `370.34 → 0.018 ms (−99.995 %)`, ráfaga `p95 −89.1 %`, `0` llamadas al PDP caído | Aislamiento sin cascada + `S5` intacto | **PASS** |
| **I1 · Interoperabilidad** | Adapter JSON Canvas 1.0 + OpenAPI 3.1 (`pizarra-api`) | `0/12` (P3) → `12/12` (P4 live): export/import bidireccional + contrato OpenAPI | `12/12` checks | **PASS** |
| **Seguridad `S1`–`S5` (P4)** | Regresión completa sobre stack P4 (`collaboration-api ×3`) | `122/122` checks (`S1: 12`, `S2: 46`, `S3: 43`, `S4: 10`, `S5: 11` / `144` celdas) | `0` regresiones | **PASS** |
| **E2E Playwright en vivo (P4)** | `e2e/test_web_ssr.py` + `e2e/test_notifications.py` en Chromium real (`https://localhost:8443`) + `120/120` contrato gateway | **`4/4` PASSED en `21.85 s`** (`7.40 s`, `6.84 s`, `3.72 s`, `1.45 s`) + `120/120` CI | `0` fallos | **PASS** |

---

## 2. Rendimiento y curvas de rodilla (P4)

### 2.1 P1 — Load Balancer (`collaboration-api`, curva de rodilla completa `1 → 200 VUs`)

Para observar la **rampa lineal inicial → rodilla → meseta** con el mismo rigor que en P3 (además de la campaña previa de `36` corridas en `rendimiento/load-balancer/resultados/`), se ejecutó la curva granular `1, 2, 5, 10, 25, 50, 100, 200 VUs` (`5 s` warmup + `15 s` medición, `sleep 50 ms`, `1 CPU / 512 MiB` por réplica) en `docs/p4/evidencia/P1-rodilla-completa/resultados-p1-rodilla-completa.csv`:

| VUs | `N = 1` req/s | `N = 1` p50 (ms) | `N = 1` p95 (ms) | `N = 3` req/s | `N = 3` p50 (ms) | `N = 3` p95 (ms) | Ganancia Throughput | Reducción `p95` | Errores (%) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 17.5 | 6.0 | 8.1 | 17.4 | 6.2 | 8.5 | 1.00× (zona lineal) | — | 0.00 |
| 2 | 33.7 | 8.6 | 11.5 | 34.8 | 6.5 | 8.4 | 1.03× (zona lineal) | −27.0 % | 0.00 |
| 5 | 75.7 | 13.3 | 25.7 | 86.8 | 6.5 | 9.6 | 1.15× (zona lineal) | −62.6 % | 0.00 |
| **10** | **119.3** | **34.6** | **70.9** | **172.0** | **6.5** | **11.2** | **1.44× (rodilla N=1)** | **−84.2 %** | **0.00** |
| **25** | **136.3** | **128.6** | **241.1** | **374.8** | **11.0** | **47.1** | **2.75× (rodilla N=3)** | **−80.5 %** | **0.00** |
| 50 | 137.1 | 290.7 | 511.2 | 346.7 | 86.6 | 168.9 | 2.53× | −67.0 % | 0.00 |
| 100 | 132.9 | 662.2 | 1 013.4 | 350.7 | 217.7 | 384.7 | 2.64× | −62.0 % | 0.00 |
| **200** | **134.9** | **1 390.0** | **2 066.2** | **358.4** | **479.6** | **765.7** | **2.66×** | **−62.9 %** | **0.00** |

- **Interpretación analítica:** con `N = 1`, la rodilla aparece en **`10 VUs`** (`p95 = 70.9 ms`) y el throughput se aplana en **`~136 req/s`** (coherente con $X_{\max} = 1 / 6.74\text{ ms} = 148.3\text{ req/s}$ de la Ley de Utilización). Al escalar a `N = 3`, la rodilla se desplaza **`2.5×` a la derecha (`25 VUs`)**, alcanzando **`374.8 req/s` (`2.75×`)** con `p95 = 47.1 ms` (**`−80.5 %`**) y sosteniendo **`−62.9 %`** de latencia a `200 VUs` con `0.00 %` de errores.
- **Integridad del Outbox distribuido (`docs/p4/evidencia/P1/outbox-duplicados.json`):** `180/180` eventos de `30` tableros repartidos entre las 3 réplicas (`70`, `35` y `75`) en `2.6 s` con **`0` duplicados y `0` pérdidas**.

![P1 Load Balancer: Curva de rodilla completa N=1 vs N=3 (1 a 200 VUs)](evidencia/graficas/figura-1-p1-rodilla-load-balancer.png)
*Figura 1. P1 — Load Balancer (`collaboration-api` `N = 1` vs `N = 3`, `1 → 200 VUs`): rampa lineal, desplazamiento `2.5×` de la rodilla (`10 → 25 VUs`), pico `2.75×` (`374.8 req/s`) y caída de `p95` del `62.9 %` a `200 VUs`.*

---

### 2.2 P2 — Event Coalescing / Micro-Batching (50 ms) y Write-Behind (`pixels-api` + `pizarra-api`)

Evidencia consolidada en `rendimiento/pixels/resultados/resumen.md` y `docs/p4/evidencia/P2/p2-resumen.json`:

| Configuración `pixels-api` | VUs | p50 (ms) | p95 (ms) | p99 (ms) | msg/s | CPU (%) | Mem max (MiB) | Errores (%) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline (`batch = 0 ms`) | 100 | 3.0 | 9.0 | 80.0 | 3 025 | 11.1 | 6.9 | 0.00 |
| Baseline (`batch = 0 ms`) | 500 | 93.0 | 274.0 | 1 200.0 | 74 236 | 68.0 | 15.5 | 0.00 |
| **Baseline (`batch = 0 ms`)** | **1 000** | **9 900.0** | **12 624.0** | **13 888.0** | **29 511** | **98.7** | **28.6** | **100.00** |
| Baseline (`batch = 0 ms`) | 2 000 | 2 758.0 | 3 340.0 | 5 432.0 | 1 800 | 99.5 | 63.1 | 100.00 |
| Variante P2 (`batch = 50 ms`) | 100 | 3.0 | 8.0 | 23.0 | 1 833 | 8.9 | 5.6 | 0.00 |
| Variante P2 (`batch = 50 ms`) | 500 | 19.0 | 58.0 | 258.0 | 13 472 | 35.6 | 17.1 | 0.00 |
| **Variante P2 (`batch = 50 ms`)** | **1 000** | **68.0** | **137.0** | **639.0** | **26 807** | **38.5** | **38.6** | **0.00** |
| Variante P2 (`batch = 50 ms`) | 2 000 | 815.0 | 1 852.0 | 18 356.0 | 49 709 | 99.0 | 109.0 | 0.00 |

- Con micro-batching de `50 ms`, la demanda CPU por píxel baja **`2.56×`** (`5.13 → 2.00 ms`), el `p95` a `1 000 VUs` cae **`−98.9 %`** (`137 ms`, `0 %` errores) y el throughput útil a `2 000 VUs` crece **`58.7×`** con `0 %` errores.
- En `pizarra-api`, **Write-Behind** consolida `100` operaciones en **`3` flushes** a PostgreSQL (`seqs: 41, 82, 100`, **`−97.0 %`** de transacciones BD).

![P2 Event Coalescing y Write-Behind: curva de rodilla en Pixels y reducción de transacciones en Pizarra](evidencia/graficas/figura-2-p2-pixels-rodilla-y-write-behind.png)
*Figura 2. P2 — Curva de rodilla WebSocket en `pixels-api` (escala logarítmica) e impacto en demanda CPU y flushes de `pizarra-api`.*

---

### 2.3 Notificaciones — Curva de rodilla sostenida (10 niveles `1 → 300 VUs`)

Campaña sostenida ejecutada en vivo (`docs/p4/evidencia/notificaciones-rodilla/resultados-notificaciones-rodilla-p4.csv`, `5 s` warmup + `20 s` medición por nivel, `sleep 100 ms`, `notification-api` acotada a `1 CPU` → RabbitMQ → `message-worker`):

| VUs | Reqs totales | Throughput (req/s) | Latencia p50 (ms) | Latencia p95 (ms) | Error HTTP (%) | CPU `notification-api` (%) | Zona |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 238 | 9.5 | 3.9 | 6.6 | 0.00 | 4.7 | Lineal |
| 5 | 1 190 | 47.5 | 4.3 | 7.0 | 0.00 | 12.8 | Lineal |
| 10 | 2 380 | 95.0 | 4.2 | 7.1 | 0.00 | 22.0 | Lineal |
| 25 | 5 928 | 236.2 | 4.3 | 9.6 | 0.00 | 39.0 | Lineal |
| 50 | 11 726 | 467.2 | 5.1 | 10.8 | 0.00 | 61.1 | Lineal |
| 75 | 17 347 | 691.8 | 6.5 | 15.2 | 0.00 | 76.8 | Lineal alta |
| **100** | **22 441** | **894.6** | **7.5** | **37.3** | **0.00** | **97.3** | **Rodilla / pico óptimo** |
| **150** | **12 796** | **504.1** | **98.3** | **510.8** | **0.37** | **84.3** | **Quiebre / thrashing** |
| 200 | 8 130 | 320.1 | 500.8 | 857.8 | 0.71 | 99.7 | Colapso de cola |
| 300 | 8 305 | 322.7 | 809.1 | 1 300.0 | 0.71 | 83.8 | Saturación severa |

- Curva clásica de **retroceso de throughput (Ley de Escalabilidad Universal)**: crecimiento lineal perfecto hasta `75 VUs` (`p95 ≤ 15.2 ms`), **rodilla exacta y pico en `100 VUs` (`894.6 req/s`, `97.3 %` CPU, `0.00 %` err)** y **quiebre en `150 VUs`** (el throughput cae `−44 %`, `p95` salta `13.7×` a `510.8 ms` y comienzan los errores HTTP; con cargas sostenidas de `50 req/s` en el banco `s4sat`, los mensajes rechazados se derivan correctamente a `notifications.tasks.dlq`).

![Notificaciones: curva de rodilla sostenida 1 a 300 VUs](evidencia/graficas/figura-3-notificaciones-rodilla-saturacion.png)
*Figura 3. Notificaciones — Curva de rodilla sostenida (`1 → 300 VUs`): rampa lineal, pico óptimo en `100 VUs` (`894.6 req/s`) y quiebre por saturación en `150 VUs`.*

---

### 2.4 Curvas de rodilla complementarias: Boards REST (`1 → 3 000 VUs`) y Pizarra WebSocket en P4 (`1 → 200 VUs` + control 15 salas)

- **Boards REST (`rendimiento/boards/lab6-curva-3000vus/`):** `1` réplica (`1 CPU`, `sleep(1)`) alcanza la 1.ª rodilla en `150–300 VUs` (`~113.8 req/s`), sostiene `0 %` errores hasta `2 200 VUs` y quiebra exactamente en `2 400 VUs` (`3.71 % → 16.78 %` en `3 000 VUs`).
- **Pizarra WebSocket en P4 (`rendimiento/pizarra-ws/resultados/resultados-pizarra-ws.csv`):** al corregir `compose.pizarra.yml` para levantar el tope S2 de `30 WS` en `reverse-proxy`, se midió la capacidad real sobre la arquitectura P4 (con **P2 Write-Behind activo**):

| Modo | VUs | msg/s | `ops` enviados | `ack` recibidos | Tasa `ack` (%) | RTT avg (ms) | RTT p95 (ms) | Error WS (%) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 sala (`O(N²)`) | 1 | 2.2 | 21 | 21 | 100.0 | 3.9 | 11.0 | 0.00 |
| 1 sala (`O(N²)`) | 10 | 212.5 | 210 | 210 | 100.0 | 3.9 | 8.5 | 0.00 |
| 1 sala (`O(N²)`) | 25 | 1 320.8 | 525 | 524 | 99.8 | 5.3 | 12.0 | 13.79 |
| **1 sala (Óptimo P4)** | **50** | **5 253.6** | **1 051** | **1 047** | **99.6** | **11.5** | **29.0** | **0.00** |
| **1 sala (Rodilla)** | **75** | **11 175.9** | **1 575** | **1 290** | **81.9** | **2 216.0** | **3 408.6** | **0.00** |
| 1 sala (Saturación) | 100 | 11 309.7 | 2 094 | 570 | 27.2 | 9 666.2 | 12 211.3 | 0.00 |
| 1 sala (Saturación) | 125 | 10 997.5 | 2 627 | 184 | 7.0 | 14 764.0 | 16 638.3 | 0.79 |
| 1 sala (Quiebre) | 150 | 9 127.3 | 3 151 | 0 | 0.0 | — | — | 0.00 |
| 1 sala (Colapso) | 200 | 6 930.3 | 4 184 | 0 | 0.0 | — | — | 0.00 |
| **Control 15 salas** | **150** | **3 235.4** | **3 149** | **3 148** | **99.97** | **6.3** | **20.0** | **0.00** |

- **Comparativa P3 → P4 en Pizarra-WS:** gracias a **P2 Write-Behind**, en `50 VUs` el `RTT p95` cayó **`7.2×`** (`210 ms` en P3 → **`29.0 ms`** en P4), el pico de fan-out subió **`+36.6 %`** (`8 281 → 11 310 msg/s`) y el control multisala (`150 VUs` en 15 salas) pasó de `80.6 %` en P3 a **`99.97 %` de `ack` (`3 148/3 149`) con `RTT p95 = 20.0 ms`** en P4 (frente a `0.0 %` en 1 sala con los mismos `150 VUs`), confirmando de forma concluyente que el límite de una sala es exclusivamente el fan-out cuadrático $O(N^2)$.

![Curvas de rodilla de Boards REST 3000 VUs y Pizarra WebSocket en P4](evidencia/graficas/figura-4-pizarra-ws-y-boards-rodillas.png)
*Figura 4. Curvas de rodilla complementarias: `GET /api/boards` hasta `3 000 VUs` (panel A) y `pizarra-api` WebSocket P4 en 9 niveles + control multisala de 15 salas (panel B).*

---

## 3. Evidencias de Confiabilidad (`R1`, `R2`, `R3`, `R4`)

- **R1 — Replication PostgreSQL (`docs/p4/evidencia/R1/RESULTADOS-R1.md`):** replicación síncrona (`streaming|sync`, `remote_apply`). Tras caída controlada del primario y promoción del standby: **`RPO = 0`**, **`RTO DB = 0.658 s`**, **`RTO REST = 0.817 s`** (`≤ 15 s`), regresión **`S4 = 10/10`**.
- **R2 — Service Discovery (`docs/p4/evidencia/R2/r2-resumen.json`):** descubrimiento de nueva réplica en **`0.194 s`**, recreación de IP en **`0.170 s`**, y bajo `SIGKILL` con `20 req/s` (`245` peticiones): **`0` errores `502`/`5xx`**, `p50 = 20.98 ms` y **`0` reinicios de proxy**.
- **R3 — Clúster MongoDB `rs0` (`docs/p4/R3-AUTONOMOUS-EXECUTION-REPORT.md`):** `19/19` pruebas Rust (`17` unitarias + `2` RS), `CircuitBreakerR4Test` Java PASS. Ante `SIGKILL` (`die 137`) del `PRIMARY`: **`RTO Chat = 5.870 s`** (`0` duplicados), **`RTO Pixels = 7.025 s`** (**`100/100`** píxeles reconciliados por mayoría con coordenadas y secuencias FIFO exactas).
- **R4 — Circuit Breaker `PEP ↔ PDP` (`docs/p4/evidencia/R4/`):** `10/10` comprobaciones PASS. Bajo caída del PDP: `p95` decisión PEP **`370.34 → 0.018 ms (−99.995 %)`**, `p95` ráfaga 20 reqs **`397.89 → 43.36 ms (−89.1 %)`**, llamadas al PDP caído **`21 → 0`**, regresión `S5` intacta.

![Confiabilidad P4: tiempos de recuperación R1, R2, R3 y aislamiento de fallos R4](evidencia/graficas/figura-5-confiabilidad-r1-r2-r3-r4.png)
*Figura 5. Confiabilidad P4 — Tiempos de recuperación `R1`, `R2`, `R3` frente al umbral `≤ 15 s` (panel A) y efecto de `R4` Circuit Breaker (panel B).*

---

## 4. Interoperabilidad (`I1`), Regresión de Seguridad (`S1`–`S5`) y E2E Playwright en vivo

### 4.1 I1 — Interoperabilidad (`docs/p4/evidencia/I1/`)
- Evolución **`0/12` (P3) → `12/12` PASS (P4 live)**: contrato OpenAPI 3.1 publicado, exportación e importación bidireccional JSON Canvas 1.0 sin pérdida estructural y enrutamiento validado en `gateway`.

### 4.2 Regresión de Seguridad `S1`–`S5` sobre P4 (`docs/p4/evidencia/seguridad/resumen.json`)
- **`122/122` checks PASS (`0` fallos)** con `collaboration-api ×3`: `S1 (12/12 · 3.3 s)`, `S2 (46/46 · 63.6 s)`, `S3 (43/43 · 305.3 s)`, `S4 (10/10 · 0.4 s)`, `S5 (11/11 · 144 celdas · 22.7 s)`.

### 4.3 Pruebas End-to-End (`Playwright` en vivo sobre stack P4) y Contrato Gateway
Ejecutadas en vivo contra el stack P4 de 17 contenedores (`https://localhost:8443` con TLS 1.3 + CA local, evidencia en `docs/p4/evidencia/e2e/e2e-p4-salida.txt`):

| Prueba E2E / Suite | Duración medida | Flujo completo validado | Resultado |
|---|---:|---|---|
| `e2e/test_web_ssr.py::test_recorrido_web_completo` | **7.40 s** | Registro, login, creación de tablero, apertura de pizarra, chat y persistencia tras recarga | **PASSED** |
| `e2e/test_notifications.py::test_notifications_and_chat_read_receipts` | **6.84 s** | Mensaje de chat → Outbox → `notification-api` → RabbitMQ → `message-worker` → notificación y *read receipt* en navegador | **PASSED** |
| `e2e/test_web_ssr.py::test_ssr_real_y_privado_sin_javascript` | **3.72 s** | Renderizado SSR en servidor, redirección privada sin JS y cookies `HttpOnly; Secure` | **PASSED** |
| `e2e/test_web_ssr.py::test_roles_y_cierre_de_sesion` | **1.45 s** | Invitación con rol, validación de permisos en UI y logout con revocación | **PASSED** |
| **Total E2E Playwright en vivo (Chromium)** | **21.85 s** | **`4/4` flujos críticos de punta a punta sobre 17 contenedores** | **100 % PASS** |
| `gateway/tests/contract.test.mjs` (CI) | `22.6 s` | `120/120` pruebas de contrato (`reverse-proxy + api-gateway`) | **120/120 PASS** |

![Resumen integral de cobertura de testing P4 y tiempos reales E2E Playwright](evidencia/graficas/figura-6-cobertura-e2e-interoperabilidad-y-seguridad-p4.png)
*Figura 6. Cobertura total verificada en P4 (`287/287` comprobaciones sin fallos, panel A) y tiempos reales de ejecución en vivo de la suite E2E Playwright sobre el stack P4 (panel B).*
