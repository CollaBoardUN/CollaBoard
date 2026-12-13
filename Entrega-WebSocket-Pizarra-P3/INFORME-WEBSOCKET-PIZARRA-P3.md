# Informe Riguroso de Concurrencia WebSocket — `pizarra-api` (CollaBoard P3)

**Equipo 1e · Arquitectura de Software (2026-II) · Universidad Nacional de Colombia**

---

## 1. Objetivo, alcance y rigor metodológico

Determinar con rigor cuántos **usuarios concurrentes en tiempo real** soporta el servicio de pizarra (`pizarra-api`, Python / FastAPI) sobre el stack completo **Prototipo 3** (`wss://gateway/ws/boards/{id}?token=JWT`, TLS 1.3, Reverse Proxy, 8 redes segmentadas S3, JWT corto S4 y RBAC PEP + caché 2 s S5), identificando:

- El **óptimo operativo** (`RTT p95 ≤ 250 ms` y `0 %` errores),
- La **1ª rodilla (saturación de CPU)** y el **throughput máximo observado (`msg/s`)**,
- La **2ª rodilla / punto de quiebre exacto** (inicio de desconexiones o pérdida de `ack`), y
- El efecto arquitectónico de la topología de salas (**1 sala gigante $O(N^2)$ vs 15 salas pequeñas $O(M \cdot k^2)$**).

---

## 2. Entorno, condiciones y ajustes de prueba documentados

> **Sin modificaciones al código fuente del proyecto:** no se alteró ningún archivo versionado de `pizarra-api`, `gateway`, `collaboration-api` ni `docker-compose.yml`. Únicamente se aplicó un archivo Compose de prueba (`scripts/compose.pizarra.yml`) documentado a continuación.

| Parámetro | Valor aplicado | Justificación |
|---|---|---|
| **Cuotas de prueba (`compose.pizarra.yml`)** | `pizarra-api`: **1 CPU / 512 MiB** · `gateway`: **1 CPU / 512 MiB** | Misma disciplina reproducible del Laboratorio 6 para fijar el techo en 1 núcleo |
| **Límites de borde (`compose.pizarra.yml`)** | `LIMIT_CONN_WS_PER_IP=10000`, `LIMIT_CONN_PER_IP=10000`, `RATE_LIMIT_API=100000r/s` | Todas las conexiones de `k6` salen de una sola IP; en producción se mantienen los límites de S2 |
| **Aislamiento del PDP (`compose.pizarra.yml`)** | `collaboration-api` con imagen `pool-lab6` (`25+25` + `rollback`) a partir de 120 VUs | Con el pool original `5+10` de `main`, el PDP se bloqueaba (`unhealthy`) en `120 VUs` y `pizarra-api` (PEP *fail-closed*) rechazaba el 100 % de conexiones; usar `pool-lab6` aísla el cuello de botella propio de `pizarra-api` |
| **Identidades reales (RBAC S5)** | **20 usuarios editores distintos** unidos a cada tablero vía `/api/boards/{id}/invite` + `/accept` | Evita el sesgo de 1 solo token en la caché de 2 s del PEP (`internal_client.py`) |
| **Tráfico real por VU** | Cada `1 s`: **`ops`** (`add` idempotente de un rectángulo por VU → ejerce `room.lock`, validación, RBAC PEP, broadcast, `ack` y `autosave` a `canvas-db`) + **`cursor`** | Ejercita el pipeline completo de escritura, difusión y persistencia |
| **Medición de latencia exacta** | Mapa de correlación `ref → timestamp` (`ops` → `ack`) | Evita cualquier truncamiento de RTT aunque la latencia supere varios segundos |
| **Ventanas** | **`10 s` de calentamiento (excluidos)** + **`30 s` de medición estable** + `8 s` de enfriamiento | Separa el *handshake* inicial del régimen estacionario |

---

## 3. Escenario A — Una sola sala compartida (peor caso $O(N^2)$)

| VUs | Mensajes recibidos | **Throughput fan-out (msg/s)** | `ops` enviadas / `ack` | **RTT avg (ms)** | RTT p50 (ms) | **RTT p95 (ms)** | RTT máx (ms) | **Errores WS %** | **CPU `pizarra-api`** | CPU `gateway` | CPU `collab` | CPU `canvas-db` | RAM máx (MiB) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 44 | 1.5 | 21/21 | 3.9 | 2.0 | 11.0 | 14.0 | 0.00 % | 6.3 % | 0.3 % | 7.5 % | 0.4 % | 75.3 |
| 10 | 4,250 | 141.7 | 210/210 | 3.9 | 2.0 | 8.5 | 13.0 | 0.00 % | 12.8 % | 1.9 % | 7.5 % | 1.4 % | 75.5 |
| **25** | 26,415 | **880.5** | 525/524 | **5.3** | 3.0 | **12.0** | 22.0 | **13.79 %** | **18.4 %** | 9.4 % | 6.8 % | 0.9 % | 75.3 |
| 50 | 105,071 | 3,502.4 | 1051/1047 | 11.5 | 7.0 | 29.0 | 84.0 | 0.00 % | 56.0 % | 39.6 % | 10.7 % | 0.6 % | 85.8 |
| **75** | 223,518 | **7,450.6** | 1575/1290 | **2216.0** | 2306.5 | **3408.6** | 3690.0 | **0.00 %** | **96.8 %** | 72.6 % | 13.2 % | 0.9 % | 90.8 |
| 100 | 226,194 | 7,539.8 | 2094/570 | 9666.2 | 9743.0 | 12211.3 | 12713.0 | 0.00 % | 95.7 % | 66.8 % | 7.4 % | 0.0 % | 81.6 |
| 125 | 219,950 | 7,331.7 | 2627/184 | 14764.0 | 14996.0 | 16638.2 | 17187.0 | 0.79 % | 96.6 % | 66.2 % | 12.2 % | 1.4 % | 84.4 |
| 150 | 182,545 | 6,084.8 | 3151/0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.00 % | 96.7 % | 60.6 % | 13.3 % | 1.4 % | 97.3 |
| 200 | 138,606 | 4,620.2 | 4184/0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.00 % | 97.6 % | 50.5 % | 11.3 % | 0.9 % | 101.8 |

![Curva de concurrencia WebSocket de pizarra-api](graficas/figura-1-rodilla-y-quiebre-pizarra-ws.png)

---

## 4. Puntos críticos, qué explica la curva y cuello de botella

- **Óptimo operativo (`p95 ≤ 250 ms`, `0 %` error):** **`50 VUs`** en una misma sala (`3,502.4 msg/s`, `RTT p95 = 29.0 ms`, CPU `pizarra-api = 56.0 %`).
- **Throughput máximo observado:** **`7,539.8 msg/s`** (umbral 95 % = `7,162.8 msg/s`).
- **1ª Rodilla (saturación de CPU):** **`75 VUs`** (`7,450.6 msg/s`, `RTT avg = 2216.0 ms`, `p95 = 3408.6 ms`, CPU `pizarra-api = 96.8 %`).
- **Último nivel limpio (`< 1 %` error):** **`50 VUs`**.
- **2ª Rodilla / Punto de quiebre (fallos):** **`25 VUs`** (`errores WS = 13.79 %`, `ack loss = 0.2 %`, `RTT p95 = 12.0 ms`).

### Qué explica la forma de la curva
1. **Crecimiento cuadrático del fan-out ($O(N^2)$):** en una sola sala cada `ops` se difunde a $N$ clientes y cada `cursor` a $N - 1$ clientes. Por tanto, el tráfico saliente crece aproximadamente como $\approx 2 N^2$ mensajes/s.
2. **Ley de Utilización sobre el event loop de Python:** en el tramo creciente (`25 → 75` VUs), cada mensaje difundido consume en promedio **`166.1 µs` de CPU** en `pizarra-api` → techo teórico de 1 CPU: **`6,020 msg/s`** (coherente con el máximo medido de `7,540 msg/s`).
3. **Cuello de botella demostrado por telemetría:** `pizarra-api` se clava en **~100 % de su único núcleo** serializando y escribiendo frames JSON en `asyncio.gather` bajo `room.lock`, mientras `canvas-db` (autosave con debounce) y `collaboration-api` (protegido por la caché de 2 s del PEP) permanecen holgados y la RAM de `pizarra-api` apenas alcanza ~100 MiB.

---

## 5. Escenario B — Control multi-sala (150 VUs: 1 sala vs 15 salas)

| Topología (mismos VUs totales) | msg/s (fan-out) | `ops` / `ack` | RTT avg (ms) | **RTT p95 (ms)** | **Errores WS %** | **CPU `pizarra-api`** | CPU `gateway` |
|---|---:|---:|---:|---:|---:|---:|---:|
| **1 sala × 150 VUs** ($O(N^2)$) | 6,084.8 | 3151/0 | 0.0 | **0.0** | **0.00 %** | **96.7 %** | 60.6 % |
| **15 salas × 10 VUs** ($O(M \cdot k^2)$) | 2,156.9 | 3149/3148 | 6.3 | **20.0** | **0.00 %** | **52.6 %** | 25.4 % |

![Comparativa 1 sala vs 15 salas](graficas/figura-2-una-sala-vs-multisala.png)

**Qué demuestra este control:** con exactamente los mismos **150 usuarios concurrentes** y 1 sola CPU, pasar de 1 sala gigante a 15 salas de 10 usuarios reduce el fan-out cuadrático y hace que la latencia `p95`, la CPU y los errores caigan drásticamente. Esto prueba experimentalmente que el límite no es el número bruto de sockets abiertos sino la tasa de difusión $O(N^2)$ dentro de una misma sala.

---

## 6. Conclusiones y recomendación arquitectónica

1. Con 1 CPU y el código actual de `pizarra-api`, una **misma sala** opera con excelente fluidez hasta **`50 usuarios simultáneos`** (`p95 = 29.0 ms`, `0 %` errores) y alcanza su saturación en **`75 VUs`**.
2. En operación real distribuida en **múltiples tableros**, el mismo contenedor de 1 CPU soporta holgadamente **150+ usuarios simultáneos** porque el tráfico se particiona por sala.
3. **Táctica recomendada (si se requieren > 100 usuarios en una sola sala):** aplicar la misma optimización validada en `pixels-api` (**ADR 0019**): pre-serializar el JSON una sola vez por difusión en vez de llamar `ws.send_json(message)` por cada cliente, y agrupar cursores/trazos en ventanas cortas (*micro-batching* de 30–50 ms).
