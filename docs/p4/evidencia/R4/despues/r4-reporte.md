# Evidencia Automatizada — Escenario R4 (Circuit Breaker + Bulkhead + Degradación Elegante)

- **Fecha UTC**: `2026-12-03T03:29:58.487182+00:00`
- ** Árbol evaluado**: `C:\Users\david\Documents\UN\2026-02\ArquiSoft\Proyecto\Entrega 4\CollaBoard-p4-r4`
- **Modo**: `inprocess`
- **Resultado global**: **10/10 comprobaciones en `OK`**

| Código | Estado | Comprobación | Evidencia cuantitativa |
| :--- | :---: | :--- | :--- |
| `R4-01` | **OK** | Configuración de resiliencia PEP->PDP en Pizarra, Chat y Compose | pizarra_timeout=0.8s, chat_timeout=800ms, pizarra_cb=True, chat_cb=True, bulkhead=True |
| `R4-02` | **OK** | Endpoint interno de telemetría /internal/canvas/circuit-breaker con X-Service-Token | sin_token=401, con_token=200, body_keys=['service', 'target', 'state', 'consecutive_failures', 'failure_threshold', 'recovery_timeout_seconds', 'http_timeout_seconds', 'stale_readonly_ttl_seconds', 'retry_after_seconds', 'transitions', 'total_successes', 'total_failures', 'fast_fails', 'bulkhead_in_flight', 'bulkhead_max_concurrency', 'bulkhead_rejections', 'stale_readonly_fallbacks', 'fail_closed_rejections', 'cache'] |
| `R4-03` | **OK** | Respuestas 403/404 de negocio NO disparan el Circuit Breaker | state=CLOSED, consecutive_failures=0 |
| `R4-04` | **OK** | Apertura CLOSED -> OPEN tras 3 fallos y 0 llamadas de red durante la ráfaga | state=OPEN, llamadas_al_PDP_en_rafaga_de_20=0/20 |
| `R4-05` | **OK** | Latencia Fail-Fast en estado OPEN (PEP p95 < 2 ms vs bloqueo por timeout) | pep_p95=0.018 ms (total_20=0.232 ms), http_e2e_p95=43.355 ms (total_20=662.85 ms) |
| `R4-06` | **OK** | WebSockets colaborativos sobreviven caída temporal del PDP (0 falsos 4403) | ana_close=None, beto_close=None, beto_ops_response=pdp_degraded |
| `R4-07` | **OK** | Lectura REST degradada Stale-While-Error (200 OK + X-Authz-Degraded: true) | respuestas_200=20/20, cabeceras_degraded=20/20 |
| `R4-08` | **OK** | Mutaciones y sujetos no cacheados fallan cerrado (503 / pdp_degraded / WS 1011) | post_version=503, unknown_get=503, ws_ops=pdp_degraded, unknown_ws_close=1011 |
| `R4-09` | **OK** | Bulkhead limita llamadas simultáneas en vuelo hacia el PDP (<= max_concurrency) | pico_en_vuelo=3 (límite=3), rechazadas_por_bulkhead=7/10 |
| `R4-10` | **OK** | Autorrecuperación OPEN -> HALF_OPEN -> CLOSED y restauración de edición en vivo | final_state=CLOSED, transitions=3, ws_editor_restored_ack=True |

## Resumen de Latencia y Absorción de Fallos (Ráfaga de 20 peticiones bajo PDP colgado)

- **Llamadas HTTP al PDP durante las 3 sondas iniciales**: `3`
- **Llamadas HTTP al PDP durante la ráfaga de 20 solicitudes**: `0/20`
- **Latencia mediana (`p50`) en ráfaga**: `31.325 ms`
- **Latencia percentil 95 (`p95`) en ráfaga**: `43.355 ms`
- **Tiempo total acumulado (20 solicitudes)**: `662.85 ms`
