# ADR 0023 — Resiliencia PEP ↔ PDP con Circuit Breaker, Bulkhead y Degradación Elegante (`Stale-While-Error`)

- **Estado:** Aceptado
- **Fecha:** 2026-12-02
- **Autores:** David Eduardo Calderón Parra (Escenario de Confiabilidad R4 · Prototipo 4)
- **Relacionado con:** ADR 0013 (Segmentación de redes S3), ADR 0015 (RBAC centralizado PDP/PEP · S5), ADR 0024 (Service Discovery DNS-SD · R2), ADR 0025 (Replication Hot/Warm Spare `board-db` · R1)

---

## 1. Contexto y problema

En el Prototipo 3 (ADR 0015, Escenario S5), CollaBoard eliminó el acoplamiento de datos hacia `board-db` centralizando las decisiones de control de acceso RBAC en un único **Policy Decision Point (`collaboration-api`)** consultado por HTTP interno (`GET /internal/boards/{id}/access?action=...`) desde dos **Policy Enforcement Points (`pizarra-api` y `chat-api`)** con una caché *Cache-Aside* de vida corta (`2 s`).

Aunque esta arquitectura resolvió la consistencia de seguridad y el principio *Database-per-Service*, introdujo una **dependencia síncrona crítica en tiempo de ejecución** con cuatro fallos de confiabilidad demostrados empíricamente sobre la línea base de P3 (`CollaBoard-correciones-proxy-y-edge`):

1. **Bloqueo prolongado por petición (*Slow Timeout*):** `pizarra-api` fijaba `INTERNAL_TIMEOUT = 5.0 s` y `chat-api` `timeout-ms = 4000 ms`. Si `collaboration-api` quedaba inaccesible o bloqueado esperando el failover de `board-db` (Escenario R1), cada petición con caché vencida retenía corrutinas o hilos de Tomcat hasta 4–5 segundos.
2. **Tormenta de reintentos sin aislamiento (*Cascading Failure*):** al carecer de *Circuit Breaker* y de *Bulkhead*, el `100 %` de las solicitudes (`21/20` en ráfaga incluyendo notificaciones de guardado) seguían golpeando al PDP degradado, impidiendo su recuperación y agotando los *pools* de conexiones salientes.
3. **Falsa expulsión masiva de WebSockets activos (`4403`):** en `pizarra-api/app/routers/ws.py`, el bucle de revalidación (`ROLE_RECHECK_SECONDS = 2.0 s`) invocaba `_role_of()`, el cual devolvía `None` tanto ante un `HTTP 404` real (miembro expulsado) como ante un `HTTP 503`/`Timeout` del PDP. En consecuencia, **una caída transitoria de apenas 3 segundos en `collaboration-api` desconectaba al `100 %` de los usuarios activos de la pizarra con código `4403 ("Ya no eres miembro")`**, destruyendo la sesión colaborativa en curso. En `chat-api`, `ChatSocketHandler.revalidate()` cerraba igualmente todas las salas con `1011`.
4. **Pérdida innecesaria de lectura para miembros ya verificados:** `GET /boards/{id}/state` devolvía un falso `404 Tablero no encontrado` apenas expiraba el TTL de `2 s`, aun cuando `canvas-db` y `pixels-nosqldb` seguían completamente operativos.

---

## 2. Decisión

Implementar en ambos PEPs (**`pizarra-api`** en Python/FastAPI y **`chat-api`** en Java 21/Spring Boot) una capa simétrica de tolerancia a fallos compuesta por **cuatro tácticas combinadas**, sin relajar las garantías *fail-closed* de S5:

### 2.1. Timeout corto acotado (`0.8 s` / `800 ms`)
- `CB_HTTP_TIMEOUT_SECONDS = 0.8` en `pizarra-api` y `COLLABORATION_TIMEOUT_MS = 800` en `chat-api`, acotando en `-84 %` (`5,0 s -> 0,8 s`) el tiempo máximo de bloqueo por sonda fallida.

### 2.2. Patrón Circuit Breaker de tres estados (`CLOSED` → `OPEN` → `HALF_OPEN` → `CLOSED`)
- **`CLOSED`:** operación normal con caché fresca (`2 s`). Solo los fallos de infraestructura (`Timeout`, error de socket o `HTTP >= 500`) incrementan `consecutive_failures`.
- **Diferenciación estricta Negocio vs. Infraestructura:** las respuestas `HTTP 403` y `HTTP 404` del PDP representan decisiones válidas de autorización; **resetean `consecutive_failures = 0`**, cierran el circuito si estaba en `HALF_OPEN` y **purgan de inmediato tanto la caché fresca como la ventana *stale*** (manteniendo intacta la revocación S5 en `<= 5 s`).
- **`OPEN`:** al alcanzar `CB_FAILURE_THRESHOLD = 3` fallos consecutivos, el circuito se abre durante `CB_RECOVERY_TIMEOUT_SECONDS = 5.0 s`. Todas las evaluaciones subsecuentes hacen *fail-fast* en memoria (`p95 = 0,018 ms`) realizando **`0` llamadas de red** hacia `collaboration-api` (incluyendo la omisión de `PATCH /internal/boards/{id}/metadata` no crítico en autosave).
- **`HALF_OPEN`:** vencido el *cooldown* de `5 s`, permite pasar **exactamente una sonda** (`_half_open_in_flight`). Si el PDP responde válidamente (`200`/`403`/`404`), transiciona a `CLOSED`; si vuelve a fallar, reabre `OPEN` por otros `5 s`.

### 2.3. Patrón Bulkhead no bloqueante (`CB_BULKHEAD_MAX_CONCURRENCY = 16`)
- Limita a `16` las llamadas HTTP simultáneas en vuelo hacia el PDP (`_bulkhead_in_flight` en `pizarra-api` y `Semaphore(16)` con `tryAcquire()` en `chat-api`), evitando que un PDP lento consuma todas las corrutinas o hilos del contenedor PEP.

### 2.4. Degradación Elegante `Stale-While-Error` solo-lectura + Mutaciones *Fail-Closed*
- Cada decisión positiva `200 OK` del PDP almacena dos marcas monotónicas: `expires_at = now + 2 s` (fresca S5) y `stale_until = now + 30 s` (`CB_STALE_READONLY_TTL_SECONDS`).
- Cuando el PDP no está disponible o el circuito está `OPEN`:
  1. **Miembro previamente verificado dentro de `stale_until` + acción de solo lectura** (`canvas:view`, `canvas:cursor`, `canvas:resync`, `canvas:version:list`, `canvas:version:read`, `chat:read`, `chat:connect`): se concede acceso degradado rebajando temporalmente el rol efectivo a **`viewer`**, añadiendo `X-Authz-Degraded: true` en HTTP y manteniendo **vivos los WebSockets colaborativos (`0` falsos cierres `4403`)**.
  2. **Cualquier acción mutante** (`ops`, `draft`, crear/renombrar/restaurar/borrar versiones, `POST /api/chat/boards/{id}/messages`): se rechaza **estrictamente *fail-closed*** con `HTTP 503 Service Unavailable` (`Retry-After: 5`) o trama WS `{"type": "error", "code": "pdp_degraded"}`, sin incrementar `seq` ni escribir en base de datos.
  3. **Sujeto no verificado previamente o ventana `stale_until` vencida (`> 30 s`):** se rechaza *fail-closed* con `HTTP 503` o cierre WS `1011` (`CLOSE_SERVER_ERROR`).

### 2.5. Observabilidad interna autenticada
- `GET /internal/canvas/circuit-breaker` (`pizarra-api`) y `GET /internal/chat/circuit-breaker` (`chat-api`), protegidos en tiempo constante con `X-Service-Token`, exponen estado, transiciones, `fast_fails`, rechazos de *bulkhead* y *fallbacks* degradados.

---

## 3. Alternativas consideradas

| Alternativa | Motivo de descarte |
|---|---|
| **1. Compartir `board-db` en modo lectura desde `pizarra-api` y `chat-api` como *fallback*** | Viola frontalmente el principio *Database-per-Service* de P2 y rompe el aislamiento de redes S3 (habría que unir `pizarra-api` y `chat-api` a `net-board`, anulando ADR 0013). |
| **2. Confiar indefinidamente en el último rol cacheado permitiendo también escrituras (`editor`/`owner`) durante la caída** | Inaceptable para S5: un miembro recién expulsado o degradado por el `owner` justo antes de la caída podría alterar o borrar el lienzo durante la ventana de indisponibilidad. Limitar la degradación exclusivamente a **solo-lectura (`viewer`) por máximo `30 s`** preserva disponibilidad sin abrir brechas de integridad. |
| **3. Delegar el Circuit Breaker a un *Service Mesh* externo (Istio / Envoy sidecars)** | Multiplicaría por dos el número de contenedores sobre un despliegue de 17 servicios, exigiría privilegios `NET_ADMIN` incompatibles con el endurecimiento Docker y aun así **no podría aplicar lógica semántica de dominio** (rebajar `editor -> viewer` en salas WebSocket ni distinguir `404` de miembro expulsado frente a `503` de caída). |
| **4. Reintentos activos con *exponential backoff* en el PEP** | En un flujo interactivo de WebSocket cada `2 s`, reintentar agrava la congestión sobre un PDP en recuperación y multiplica la latencia percibida. El patrón correcto para llamadas síncronas de alta frecuencia es *Timeout corto + Fail-Fast Circuit Breaker + Sonda única*. |

---

## 4. Consecuencias

### Positivas
- **Eliminación total de falsas expulsiones WebSocket (`4403`):** `100 %` de las sesiones WS activas sobreviven reinicios o *failovers* del PDP de hasta `30 s` y recuperan automáticamente su rol de edición apenas el circuito vuelve a `CLOSED`.
- **Corte instantáneo de cascada:** en estado `OPEN`, las llamadas al PDP caído bajan de `21/20` a **`0/20`** y el tiempo de decisión en el PEP cae de `p95 = 370,34 ms` (hasta `5 000 ms` reales) a **`0,018 ms` (`−99,995 %`)**.
- **Sinergia directa con R1 y R2:** absorbe limpiamente la ventana de `2–5 s` mientras `board-db` promueve su réplica (*Hot/Warm Spare*, R1) o mientras `gateway`/DNS-SD converge hacia otra réplica de `collaboration-api` (R2).
- **Cero regresión de seguridad S5:** `144/144` celdas RBAC siguen en `OK` y las expulsiones reales cierran el WebSocket con `4403` en `0,54 s`.

### Compromisos (*Trade-offs*)
- Durante una caída real del PDP (máximo `30 s`), un usuario expulsado en el instante exacto previo al corte podría seguir **observando** el último estado del tablero en modo solo-lectura, aunque jamás podrá modificar el lienzo, enviar mensajes ni crear versiones. Superados los `30 s`, incluso la lectura se corta con `503` / `1011`.
- El estado del Circuit Breaker es local a cada réplica de `pizarra-api` / `chat-api`, lo cual es deseable porque evita introducir Redis como nuevo punto único de fallo y converge en `<= 3` peticiones por instancia.
