# Evidencia Automatizada — Escenario R4 (Circuit Breaker + Bulkhead + Degradación Elegante)

- **Fecha UTC**: `2026-12-03T03:29:37.325100+00:00`
- ** Árbol evaluado**: `C:\Users\david\Documents\UN\2026-02\ArquiSoft\Proyecto\Entrega 4\Main entrega 3\CollaBoard-correciones-proxy-y-edge`
- **Modo**: `inprocess`
- **Resultado global**: **0/10 comprobaciones en `OK`**

| Código | Estado | Comprobación | Evidencia cuantitativa |
| :--- | :---: | :--- | :--- |
| `R4-01` | **FAIL** | Configuración de resiliencia PEP->PDP en Pizarra, Chat y Compose | pizarra_timeout=5.0s, chat_timeout=4000ms, pizarra_cb=False, chat_cb=False, bulkhead=False |
| `R4-02` | **FAIL** | Endpoint interno de telemetría /internal/canvas/circuit-breaker con X-Service-Token | sin_token=404, con_token=404, body_keys=[] |
| `R4-03` | **FAIL** | Respuestas 403/404 de negocio NO disparan el Circuit Breaker | state=NONE, consecutive_failures=N/A |
| `R4-04` | **FAIL** | Apertura CLOSED -> OPEN tras 3 fallos y 0 llamadas de red durante la ráfaga | state=NONE, llamadas_al_PDP_en_rafaga_de_20=21/20 |
| `R4-05` | **FAIL** | Latencia Fail-Fast en estado OPEN (PEP p95 < 2 ms vs bloqueo por timeout) | pep_p95=370.338 ms (total_20=7252.629 ms), http_e2e_p95=397.893 ms (total_20=7665.81 ms) |
| `R4-06` | **FAIL** | WebSockets colaborativos sobreviven caída temporal del PDP (0 falsos 4403) | ana_close=4403, beto_close=4403, beto_ops_response=None |
| `R4-07` | **FAIL** | Lectura REST degradada Stale-While-Error (200 OK + X-Authz-Degraded: true) | respuestas_200=0/20, cabeceras_degraded=0/20 |
| `R4-08` | **FAIL** | Mutaciones y sujetos no cacheados fallan cerrado (503 / pdp_degraded / WS 1011) | post_version=404, unknown_get=404, ws_ops=None, unknown_ws_close=4403 |
| `R4-09` | **FAIL** | Bulkhead limita llamadas simultáneas en vuelo hacia el PDP (<= max_concurrency) | pico_en_vuelo=10 (límite=3), rechazadas_por_bulkhead=0/10 |
| `R4-10` | **FAIL** | Autorrecuperación OPEN -> HALF_OPEN -> CLOSED y restauración de edición en vivo | final_state=NONE, transitions=0, ws_editor_restored_ack=False |

## Resumen de Latencia y Absorción de Fallos (Ráfaga de 20 peticiones bajo PDP colgado)

- **Llamadas HTTP al PDP durante las 3 sondas iniciales**: `3`
- **Llamadas HTTP al PDP durante la ráfaga de 20 solicitudes**: `21/20`
- **Latencia mediana (`p50`) en ráfaga**: `382.404 ms`
- **Latencia percentil 95 (`p95`) en ráfaga**: `397.893 ms`
- **Tiempo total acumulado (20 solicitudes)**: `7665.81 ms`
