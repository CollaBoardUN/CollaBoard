## R4 — Circuit Breaker, Bulkhead y Degradación Elegante (`Stale-While-Error`) en PEP ↔ PDP

Responsable: David Eduardo Calderón Parra · Rama: `p4/r4-circuit-breaker` · ADR: [`0023-circuit-breaker-pep-pdp.md`](../../adr/0023-circuit-breaker-pep-pdp.md)

### 1. Escenario de confiabilidad (6 partes)

| Parte | Contenido |
|---|---|
| **Fuente** | Fallo interno de infraestructura en el Policy Decision Point (`collaboration-api`) o bloqueo transitorio de su almacén `board-db` (caída de contenedor, reinicio, saturación o ventana de *failover* R1) |
| **Estímulo** | `collaboration-api` deja de responder (timeout `> 0,8 s`, rechazo de conexión) o devuelve errores `HTTP 5xx` mientras existen usuarios con sesiones WebSocket colaborativas activas y tráfico HTTP sobre `pizarra-api` y `chat-api` |
| **Artefacto** | Capa de resiliencia de los Policy Enforcement Points: `pizarra-module/pizarra-backend/app/{internal_client.py,permissions.py,routers/ws.py,routers/internal_canvas.py}` y `chat-module/.../{CollaborationClient.java,InternalChatController.java}` |
| **Entorno** | Operación normal y degradada dentro de la arquitectura de 17 contenedores y 8 redes segmentadas (`S1`–`S5` activos), con caché fresca de `2 s` vencida |
| **Respuesta** | Tras `3` fallos consecutivos de red/`5xx` (acotados por timeout de `0,8 s` y *Bulkhead* de `16` llamadas en vuelo), el **Circuit Breaker** pasa de `CLOSED` a `OPEN` (`5 s`): corta el `100 %` de llamadas al PDP (*fail-fast*), degrada a **solo-lectura (`viewer`, `Stale-While-Error` 30 s)** a los miembros previamente verificados sin expulsar sus WebSockets, bloquea *fail-closed* (`503` / `pdp_degraded`) toda escritura o usuario desconocido, y al revivir el PDP se autorrecupera mediante sonda única (`HALF_OPEN -> CLOSED`) |
| **Medida** | **`0` llamadas HTTP** al PDP caído mientras está `OPEN`; decisión *fail-fast* en **`p95 < 2 ms`** (`0,018 ms` medidos vs `370–5 000 ms` en P3); **`0` falsos cierres WebSocket `4403`** (`100 %` supervivencia de salas activas); **`100 %` de mutaciones bloqueadas (`503` / `pdp_degraded`)**; autorrecuperación completa en **`<= 5 s`** y **`144/144` celdas S5 RBAC sin regresión** |

### 2. Limitación en la línea base (Prototipo 3)

En el Prototipo 3 (`CollaBoard-correciones-proxy-y-edge`), la separación *Database-per-Service* y el autorizador centralizado S5 dejaron a `pizarra-api` y `chat-api` consultando síncronamente a `collaboration-api` cada `2–3 s` sin mecanismos de contención de fallos:

- **Timeouts largos sin interruptor (`5,0 s` en Pizarra y `4,0 s` en Chat):** cuando `collaboration-api` colgaba o se reiniciaba, cada petición retenía corrutinas/hilos varios segundos y el `100 %` de la ráfaga (`21/20` llamadas medidas) seguía golpeando al servicio caído.
- **Defecto crítico en WebSockets colaborativos (falsa expulsión `4403`):** en `ws.py`, `fetch_access_decision()` devolvía `AccessDecision(exists=False, role=None)` tanto cuando el PDP respondía `404` (miembro expulsado) como cuando lanzaba excepción o `503`. Al revalidar cada `2 s`, **`pizarra-api` interpretaba una caída temporal del PDP como una expulsión de membresía y cerraba todos los WebSockets activos con código `4403 ("Ya no eres miembro")`**.
- **Sin mamparo (*Bulkhead*) ni observabilidad:** una lentitud del PDP permitía acumular llamadas concurrentes ilimitadas y no existía ningún endpoint interno para diagnosticar el estado del enlace PEP → PDP.

### 3. Tácticas arquitectónicas aplicadas (Bass)

| Táctica (Bass) | Categoría | Cómo se aplica en CollaBoard |
|---|---|---|
| **Timeouts** | Detect Faults | Reducción del timeout HTTP interno PEP → PDP de `5,0 s / 4,0 s` a **`0,8 s` (`800 ms`)** en `httpx` (`pizarra-api`) y `RestTemplate` (`chat-api`) |
| **Circuit Breaker (Restrict Dependencies)** | Prevent / Recover from Faults | Máquina de estados `CLOSED → OPEN → HALF_OPEN → CLOSED` (`umbral = 3`, `cooldown = 5 s`) que distingue respuestas válidas `403/404` de fallos `5xx`/red y responde en `0,018 ms` sin tocar la red cuando está `OPEN` |
| **Bulkhead (Limit Concurrency)** | Prevent Ripple Effect | Tope no bloqueante de **`16` peticiones simultáneas en vuelo** (`_bulkhead_in_flight` en Python y `Semaphore(16)` en Java) para aislar el *event loop* y los hilos del contenedor |
| **Degradation (`Stale-While-Error`)** | Recover from Faults (Preparation & Repair) | Ventana de respaldo de `30 s` que degrada temporalmente a `viewer` (solo-lectura) a miembros ya verificados, manteniendo vivos los WebSockets y `GET /state` (`X-Authz-Degraded: true`) mientras rechaza *fail-closed* (`503` / `pdp_degraded`) toda mutación |
| **Condition Monitoring** | Detect Faults | Endpoints internos `GET /internal/canvas/circuit-breaker` y `GET /internal/chat/circuit-breaker` autenticados con `X-Service-Token` |

### 4. Patrón aplicado: Circuit Breaker + Bulkhead + Graceful Degradation Pattern

- **Contexto:** dos PEPs de tiempo real (`pizarra-api` y `chat-api`) validan permisos por HTTP interno contra `collaboration-api` (PDP) respetando las 8 redes aisladas de S3 (sin acceso cruzado a `board-db`).
- **Problema:** aislar una caída o lentitud transitoria de `collaboration-api` para evitar cascadas de latencia y desconexiones masivas `4403` en salas activas, **sin permitir jamás escrituras no autorizadas ni acceso a usuarios desconocidos**.
- **Solución:** cada PEP envuelve sus llamadas al PDP con un *Bulkhead* y un *Circuit Breaker* de 3 estados acoplado a una caché de doble horizonte (`expires_at = 2 s` fresca, `stale_until = 30 s` solo-lectura). En fallo del PDP, las operaciones de lectura de miembros verificados degradan a `viewer` y las mutaciones fallan cerrado (`503` / `pdp_degraded`); al recuperarse el PDP tras `5 s`, una única sonda `HALF_OPEN` cierra el circuito y restaura el rol `editor`/`owner` en caliente sobre el mismo WebSocket.
- **Dónde vive en el código:**
  - `pizarra-module/pizarra-backend/app/config.py`, `app/internal_client.py`, `app/permissions.py`, `app/routers/ws.py`, `app/routers/internal_canvas.py` y `tests/test_circuit_breaker_r4.py`.
  - `chat-module/src/main/resources/application.yml`, `service/BoardPermissions.java`, `service/CollaborationClient.java`, `api/ChatController.java`, `api/InternalChatController.java`, `security/SecurityConfig.java` y `src/test/java/edu/collaboard/chat/CircuitBreakerR4Test.java`.
  - `docker-compose.yml`, `.env.example`, `reliability-tests/r4_circuit_breaker.py` y `Pruebas en vivo/08-r4-circuit-breaker.{ps1,sh}`.

### 5. Decisiones y alternativas

| Decisión | Alternativas descartadas y por qué |
|---|---|
| **No disparar el Circuit Breaker con `HTTP 403/404`** | Un ataque o ráfaga de accesos denegados (`404` por intrusos) no debe abrir el circuito ni degradar a otros usuarios; `403/404` confirma que el PDP está vivo y purga de inmediato la caché |
| **Degradar estrictamente a `viewer` (solo-lectura) por máx. `30 s`** | Permitir escrituras cacheadas violaría S5 si el usuario acababa de ser degradado/expulsado; bloquear también lecturas en el segundo `2,1` expulsaba innecesariamente salas enteras ante micro-cortes de `3–5 s` |
| **Circuit Breaker en proceso por réplica (sin Redis ni Istio)** | Evita introducir un nuevo *Single Point of Failure* o romper el aislamiento Docker de S3, y permite aplicar semántica de dominio WebSocket (`pdp_degraded` vs `4403`) |
| **`HTTP 503` (`Retry-After: 5`) en vez de `404` cuando el PDP cae** | En P3 un fallo del PDP devolvía `404 Tablero no encontrado`, engañando al cliente y ocultando la falla de infraestructura; `503` comunica con precisión transitoriedad |

### 6. Verificación antes vs. después y regresión de seguridad (S5)

El script reproducible [`reliability-tests/r4_circuit_breaker.py`](../../../reliability-tests/r4_circuit_breaker.py) evalúa las mismas 10 propiedades tanto sobre la línea base P3 (`antes/`) como sobre P4 (`despues/`), complementado por la suite completa de regresión [`security-tests/s5_rbac.py`](../../../security-tests/s5_rbac.py):

```powershell
# 1. Medición sobre línea base Prototipo 3 (Antes: 0/10 OK)
python reliability-tests/r4_circuit_breaker.py --target-root "../Main entrega 3/CollaBoard-correciones-proxy-y-edge" --evidence docs/p4/evidencia/R4/antes

# 2. Verificación sobre Prototipo 4 con R4 activo (Después: 10/10 OK)
python reliability-tests/r4_circuit_breaker.py --evidence docs/p4/evidencia/R4/despues

# 3. Re-verificación obligatoria del Escenario de Seguridad S5 (144/144 celdas RBAC OK)
python security-tests/s5_rbac.py --mode inprocess --evidence docs/p4/evidencia/R4/s5-regresion
```

| Métrica / Comprobación | Antes (P3 línea base) | Después (P4 · R4) | Mejora / Impacto |
|---|---|---|---|
| **Timeout HTTP PEP → PDP** (`R4-01`) | `5,0 s` (Pizarra) / `4,0 s` (Chat) | **`0,8 s` / `800 ms`** | **`−84 %`** bloqueo máx. por sonda |
| **Llamadas HTTP al PDP caído en ráfaga de 20 reqs** (`R4-04`) | `21/20` (golpea siempre al PDP muerto) | **`0/20`** (`state = OPEN`) | **`−100 %`** carga sobre PDP caído |
| **Latencia `p95` de decisión PEP en fallo** (`R4-05`) | `370,34 ms` (hasta `5 000 ms` reales) | **`0,018 ms`** (*fail-fast* en RAM) | **`−99,995 %`** tiempo en PEP |
| **Tiempo acumulado de ráfaga HTTP (20 reqs)** (`R4-05`) | `7 665,81 ms` (`0/20` exitosas) | **`662,85 ms`** (`20/20` `200 OK`) | **`−91,35 %`** tiempo total |
| **Supervivencia de WebSockets activos** (`R4-06`) | **Falso cierre `4403`** en Ana y Beto (`0 %`) | **`100 %` abiertos (`0` falsos `4403`)** | Continuidad total de sala |
| **Mutaciones y desconocidos en caída** (`R4-08`) | Falso `404` / cierre `4403` ambiguo | **`503` + `pdp_degraded` + WS `1011`** | **100 % *Fail-Closed* semántico** |
| **Control de concurrencia Bulkhead** (`R4-09`) | Sin límite (`10/10` en vuelo) | **Pico `3/3` (`7/10` aisladas)** | Protege *event loop* / hilos |
| **Autorrecuperación `OPEN → HALF_OPEN → CLOSED`** (`R4-10`) | No aplica (sockets ya expulsados) | **`CLOSED` + `ack seq=2` sin reconectar** | Recuperación transparente `<= 5 s` |
| **Regresión de Seguridad S5 (`s5_rbac.py`)** | `144/144` celdas OK | **`144/144` celdas OK (`0` fallos)** | Expulsión real `4403` en `0,54 s` |

### 7. Preguntas clave para sustentación

1. **¿Cómo evitan que el modo degradado rompa la seguridad RBAC de S5?** Primero, nunca concede acceso a usuarios que no tuvieran una decisión positiva previa en memoria (`503` / `1011`). Segundo, rebaja cualquier rol previo (`owner` o `editor`) estrictamente a **`viewer` (solo-lectura)** por un máximo de `30 s`, rechazando toda mutación con `503` o `pdp_degraded`. Tercero, si el PDP responde `403` o `404`, esa respuesta purga al instante la ventana *stale* y cierra el WebSocket con `4403`.
2. **¿Por qué un ataque de usuarios sin permiso (`404`) no abre el Circuit Breaker para los demás?** Porque `record_failure()` solo se invoca ante errores de transporte, timeouts o códigos `HTTP >= 500`. Un `403` o `404` invoca `record_success()`, demostrando que el PDP está sano.
3. **¿Cómo se complementa R4 con el trabajo del resto del equipo (R1 y R2)?** Cuando `board-db` ejecuta su *failover* a la réplica (R1) o cuando Docker DNS-SD / `gateway` rota hacia otra instancia de `collaboration-api` (R2), pueden ocurrir `2–5 s` de errores `502/503` internos; R4 absorbe exactamente esa ventana evitando que los usuarios conectados a la pizarra o al chat sean desconectados.
