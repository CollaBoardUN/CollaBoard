# Cambios en las Vistas Arquitectónicas — Escenario R4 (Circuit Breaker + Bulkhead + Graceful Degradation PEP ↔ PDP)

**Responsable:** David Eduardo Calderón Parra · **Color en Draw.io:** Rojo (`#D62828`) · **Rama / Carpeta:** `p4/r4-circuit-breaker-pep-pdp` (`CollaBoard-p4-r4`)

Partiendo de la línea base consolidada de **17 contenedores y 8 redes** al cierre del Prototipo 3 (`CollaBoard-correciones-proxy-y-edge`, con `reverse-proxy` en red `edge` separado de `gateway` en red `app`), este documento describe **qué cambió** en cada una de las cuatro vistas estructurales más el diagrama de secuencia de R4, y **el porqué arquitectónico** de cada modificación en color **rojo (`#D62828`)**.

### Archivos `.drawio` entregados en esta carpeta
- [`vista-cc.P4-R4.drawio`](vista-cc.P4-R4.drawio) — Vista de Componentes y Conectores actualizada a 17 contenedores con bloques `«Fault Tolerance · R4»` en `pizarra-api` y `chat-api`.
- [`vista-despliegue.P4-R4.drawio`](vista-despliegue.P4-R4.drawio) — Vista de Despliegue sobre las 8 redes aisladas con parámetros `CB_*`, `Bulkhead` y `Timeout` en `pizarra-api` y `chat-api`.
- [`vista-capas.P4-R4.drawio`](vista-capas.P4-R4.drawio) — Vista de Capas de 5 niveles resaltando `PEP + CB + Bulkhead` y los conectores horizontales resilientes hacia `Política PDP`.
- [`vista-descomposicion.P4-R4.drawio`](vista-descomposicion.P4-R4.drawio) — Vista de Descomposición incorporando los submódulos de tolerancia a fallos y degradación controlada.
- [`secuencia-R4-circuit-breaker.drawio`](secuencia-R4-circuit-breaker.drawio) — Diagrama de secuencia de las 4 fases (`CLOSED` → `OPEN` → degradación solo-lectura + escritura *fail-closed* → `HALF_OPEN` → `CLOSED`).

---

## 1. Vista de Componentes y Conectores (`vista-cc.P4-R4.drawio`)

### ¿Qué cambió?
1. Se anexaron dos bloques tácticos **`«Fault Tolerance · R4»`** en rojo (`#D62828`) acoplados a los dos *Policy Enforcement Points* del sistema:
   - **`pizarra-api [PEP]`**: `Circuit Breaker (3 fallos → OPEN 5 s) + Bulkhead (16) + Timeout 0.8 s + Stale-While-Error RO 30 s + GET /internal/canvas/circuit-breaker`.
   - **`chat-api [PEP]`**: `Circuit Breaker (3 fallos → OPEN 5 s) + Semaphore Bulkhead (16) + Timeout 800 ms + Stale RO (chat:read/connect) + GET /internal/chat/circuit-breaker`.
2. Se resaltaron en rojo los dos conectores síncronos **`GET /internal/boards/{id}/access`** desde `pizarra-api` y `chat-api` hacia **`collaboration-api [PDP]`**, indicando el corte rápido (*fail-fast* `< 0.05 ms`, `0` llamadas de red en estado `OPEN`) y la sonda única en `HALF_OPEN`.

### ¿Por qué arquitectónico?
Al desacoplar las bases de datos en P2/P3 (*Database-per-Service*) y centralizar la matriz RBAC en `collaboration-api` (Escenario S5), se introdujo una **dependencia síncrona en tiempo de ejecución** desde Pizarra y Chat hacia Colaboración. En P3, si `collaboration-api` se reiniciaba o tardaba (p. ej., durante el failover de `board-db`), cada petición sin caché esperaba hasta `5 000 ms` (`4 000 ms` en Chat), agotaba *workers* en cascada y **expulsaba falsamente el 100 % de los WebSockets activos con código `4403 ("Ya no eres miembro")`**. El interruptor de circuito y el mamparo (*Bulkhead*) cortan la propagación del fallo en el conector PEP → PDP sin regresar al antipatrón de compartir base de datos.

---

## 2. Vista de Despliegue (`vista-despliegue.P4-R4.drawio`)

### ¿Qué cambió?
1. En los contenedores **`pizarra-api`** y **`chat-api`** dentro de la red interna `app`, se añadieron las etiquetas y variables de entorno de resiliencia (`CB_FAILURE_THRESHOLD=3`, `CB_RECOVERY_TIMEOUT_SECONDS=5.0` / `CB_RECOVERY_TIMEOUT_MS=5000`, `CB_HTTP_TIMEOUT_SECONDS=0.8` / `COLLABORATION_TIMEOUT_MS=800`, `CB_BULKHEAD_MAX_CONCURRENCY=16`, `CB_STALE_READONLY_TTL_SECONDS=30.0`).
2. Se marcó **`collaboration-api`** como destino `[PDP]` protegido dentro de `app`, junto con la insignia de configuración `[R4]` y los flujos internos acotados.
3. Se preservaron intactas las **8 redes Docker** (`edge` pública única para `reverse-proxy`, más 7 redes con `internal: true`: `app`, `net-user`, `net-board`, `net-canvas`, `net-mongo`, `net-notif`, `net-mq`).

### ¿Por qué arquitectónico?
Demuestra que las tácticas de disponibilidad de R4 operan **íntegramente en la capa de aplicación dentro de la red privada `app`**, sin publicar ningún puerto nuevo al host, sin introducir *sidecars* con privilegios elevados y sin violar la segmentación de red S3 ni el borde TLS S1/S2. Además, los endpoints de telemetría (`/internal/canvas/circuit-breaker` y `/internal/chat/circuit-breaker`) quedan doblemente protegidos: inalcanzables desde Internet en el gateway y autenticados con `X-Service-Token` en tiempo constante.

---

## 3. Vista de Capas (`vista-capas.P4-R4.drawio`)

### ¿Qué cambió?
1. En **`2. Logic Tier`**, dentro del contenedor `pizarra`, se resaltaron en rojo:
   - **`API REST y WebSocket [R4]`** (`routers/ws.py` sin falsos `4403` + `routers/internal_canvas.py` con `/circuit-breaker`).
   - **`PEP + CB + Bulkhead`** (`internal_client.py` + `permissions.py` con ventana `Stale-While-Error` de `30 s`).
2. Dentro del contenedor `chat`, se resaltaron en rojo:
   - **`API REST [R4]`** (`ChatController` con `Retry-After: 5` + `InternalChatController` con `/circuit-breaker`).
   - **`PEP + CB + Bulkhead`** (`CollaborationClient.java` con `Semaphore(16)` y timeout `800 ms`).
3. Las dos flechas punteadas de **relajación horizontal PEP → PDP** (`pizarra → collaboration` y `chat → collaboration`) se actualizaron en rojo especificando el contrato de contención de fallos.

### ¿Por qué arquitectónico?
En una arquitectura en capas estricta, las **relajaciones horizontales entre servicios pares del `Logic Tier`** son el punto más propenso a fallos en cascada porque acoplan la disponibilidad de dos microservicios del mismo nivel. Encapsular el `CircuitBreaker`, el `Bulkhead` y la política `Stale-While-Error` exactamente en el adaptador `PEP` mantiene limpios los controladores de dominio y los repositorios del `Data Tier`.

---

## 4. Vista de Descomposición (`vista-descomposicion.P4-R4.drawio`)

### ¿Qué cambió?
1. Bajo **Tableros y Pizarra → `pizarra-api`**, se incorporaron dos submódulos en rojo:
   - **`Circuit Breaker + Bulkhead [R4]`** (`app/internal_client.py` y `app/routers/internal_canvas.py`).
   - **`Stale-While-Error RO 30s [R4]`** (`app/permissions.py` y `app/routers/ws.py`).
2. Bajo **Comunicación → `chat-api`**, se incorporaron dos submódulos equivalentes en rojo:
   - **`Circuit Breaker + Bulkhead [R4]`** (`CollaborationClient.java` e `InternalChatController.java`).
   - **`Stale RO + 503 en send [R4]`** (`chat:read` / `chat:connect` vivos en degradación; `chat:send` rechazado *fail-closed*).

### ¿Por qué arquitectónico?
Evidencia el principio de **alta cohesión y separación de responsabilidades**: la detección, aislamiento y recuperación del fallo del PDP viven en submódulos explícitos de infraestructura interna de cada PEP, manteniendo simetría arquitectónica entre Python/FastAPI (`pizarra-api`) y Java/Spring Boot (`chat-api`).

---

## 5. Diagrama de Secuencia — Escenario R4 (`secuencia-R4-circuit-breaker.drawio`)

```mermaid
sequenceDiagram
    autonumber
    actor Cli as Cliente Web / WS (Ana · Beto)
    participant GW as reverse-proxy -> gateway
    participant WS as pizarra-api / chat-api (REST + WS)
    participant PEP as Capa Resiliencia PEP (Cache 2s + CB + Bulkhead 16)
    participant PDP as collaboration-api (PDP)
    participant DB as canvas-db / MongoDB

    Note over Cli,PDP: Fase 1 — Circuito CLOSED (operación normal)
    Cli->>WS: WS connect + ops (rectángulo seq=1)
    WS->>PEP: fetch_access_decision(action="canvas:edit")
    PEP->>PDP: GET /internal/boards/{id}/access (timeout=0.8s)
    PDP-->>PEP: 200 OK {role:"editor"} (expires=2s, stale_until=30s)
    WS-->>Cli: ack {ref:1, seq:1}

    Note over PEP,PDP: Fase 2 — Caída/lentitud del PDP -> Apertura CLOSED -> OPEN
    PEP->>PDP: Vence TTL 2s -> 3 sondas fallidas (503 / timeout > 0.8s)
    PDP--xPEP: Error 503 / Timeout
    Note over PEP: consecutive_failures == 3 -> Estado OPEN (cooldown 5s)

    Note over Cli,DB: Fase 3 — Estado OPEN (Fail-Fast < 0.05 ms + Degradación Elegante)
    Cli->>WS: GET /boards/{id}/state (o ping / cursor / resync en WS)
    WS->>PEP: allow_request() == False -> Stale-While-Error (0 llamadas al PDP)
    WS->>DB: Consulta estado local
    WS-->>Cli: 200 OK + X-Authz-Degraded: true (WS sigue abierto, 0 falsos 4403)

    Cli->>WS: Intento de mutación (WS ops / POST /versions / POST /messages)
    PEP-->>WS: Acción mutante denegada en modo degradado (Fail-Closed)
    WS-->>Cli: WS error "pdp_degraded" / HTTP 503 (Retry-After: 5)

    Note over Cli,PDP: Fase 4 — Autorrecuperación (OPEN -> HALF_OPEN -> CLOSED tras 5 s)
    Cli->>WS: Beto envía ops (ref=3) tras cooldown
    PEP->>PDP: Sonda única HALF_OPEN -> GET /internal/boards/{id}/access
    PDP-->>PEP: 200 OK {role:"editor"} -> Estado CLOSED
    WS-->>Cli: room.set_role(editor) + ack {ref:3, seq:2} sin reconectar WS
```
