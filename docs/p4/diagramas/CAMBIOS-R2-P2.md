# Cambios en las 4 vistas arquitectónicas — R2 (Service Discovery) y P2 (Event Coalescing & Write-Behind)

**Responsable:** Stephan García · **Color en Draw.io:** Naranja (`#D97706`) · **Rama:** `p4/r2-service-discovery-y-p2-tentativo`

Partiendo de las 4 vistas finales del Prototipo 3 (`docs/p3/diagramas/finales/`), estos son los cambios exactos que se incorporan en color **naranja (`#D97706`)** para el Prototipo 4.

### Archivos `.drawio` generados en esta carpeta
- [`vista-despliegue.P4-R2-P2.drawio`](vista-despliegue.P4-R2-P2.drawio) — Vista de Despliegue actualizada con DNS-SD (`127.0.0.11 valid=5s`), `proxy_next_upstream` y `PIXELS_BATCH_INTERVAL_MS=50`.
- [`vista-capas.P4-R2-P2.drawio`](vista-capas.P4-R2-P2.drawio) — Vista de Capas actualizada con banda R2 (Service Discovery) y anotación P2 (Event Coalescing & Write-Behind).
- [`secuencia-R2-service-discovery.drawio`](secuencia-R2-service-discovery.drawio) — Diagrama de secuencia de R2 (escalado, `docker kill` y failover transparente sin `502`).
- [`secuencia-P2-coalescing-write-behind.drawio`](secuencia-P2-coalescing-write-behind.drawio) — Diagrama de secuencia de P2 (micro-batching `50 ms` con `Arc<str>` + Write-Behind).

---

## 1. Vista C&C (`01-vista-cc.P4.drawio`)

- Añadir el componente de infraestructura **`«Service Discovery» DNS-SD (127.0.0.11 · valid=5s) + Health Probes`** en la zona `app`, conectado con flecha punteada naranja (`resuelve A records cada 5 s`) desde **`reverse-proxy`** y **`gateway`**.
- Anotar en los conectores HTTP/WS salientes de `reverse-proxy` y `gateway`: `connect_timeout=2s · proxy_next_upstream (3 tries, 0% 502)`.
- Anotar dentro de **`pixels-api`** el bloque interno **`«Event Coalescing 50 ms + Arc<str> + Write-Behind mpsc(10k)»`** y dentro de **`pizarra-api`** el bloque **`«Write-Behind Autosaver (debounce 2s / max 10s)»`**.

## 2. Vista de Despliegue (`02-vista-despliegue.P4.drawio`)

- En la red `app` (`internal: true`), mostrar el resolutor embebido **`127.0.0.11:53 (DNS-SD, TTL=5s)`** resolviendo dinámicamente múltiples instancias (`collaboration-api ×N`, `gateway`, `web-ssr`, `pixels-ui`).
- En los nodos `reverse-proxy` y `gateway`, agregar la etiqueta de configuración: `NGINX_RESOLVER_VALID=5s`, `resolver_timeout=2s`, `proxy_next_upstream=error timeout 502 503 504`.
- En el nodo `pixels-api`, añadir la variable activa por defecto: `PIXELS_BATCH_INTERVAL_MS=50`.
- Mantener intactas las **8 zonas segmentadas de S3** (`edge`, `app`, `net-user`, `net-board`, `net-canvas`, `net-notif`, `net-mongo`, `net-mq`) para evidenciar compatibilidad total con la regresión de seguridad.

## 3. Vista de Capas (`03-vista-capas.P4.drawio`)

- Entre **Communication Tier** (`reverse-proxy`, `gateway`) y **Logic Tier** (APIs), añadir la banda transversal **`Service Discovery (DNS-SD + Health Probes)`** en naranja (`#D97706`).
- En **Logic Tier / Service Layer**, resaltar el módulo **`Event Coalescing & Write-Behind`** dentro de `pixels-api` (`state.rs` / `db.rs`) y `pizarra-api` (`persistence/autosave.py`) desacoplando la difusión WS del **Data Tier**.

## 4. Vista de Descomposición (`04-vista-descomposicion.P4.drawio`)

- Bajo el subsistema **Borde y Enrutamiento (`reverse-proxy` / `gateway`)**, añadir la responsabilidad: *«Descubrimiento dinámico de instancias (DNS-SD 5 s) y failover sin 502»*.
- Bajo **Lienzo de Píxeles (`pixels-api`)** y **Pizarra Colaborativa (`pizarra-api`)**, resaltar el submódulo *«Agrupación de eventos (50 ms) y persistencia diferida (Write-Behind)»*.

---

## 5. Diagrama de secuencia — R2 (Service Discovery y Failover tras `docker kill`)

```mermaid
sequenceDiagram
    autonumber
    actor Cliente as Cliente HTTPS (20 req/s)
    participant RP as reverse-proxy (edge)
    participant GW as gateway (app)
    participant DNS as Docker DNS-SD (127.0.0.11 · valid=5s)
    participant C1 as collaboration-api #1 (IP1)
    participant C2 as collaboration-api #2 (IP2)

    Note over C1,C2: Escalado --scale collaboration-api=2 (ambas healthy)
    GW->>DNS: Consulta A record "collaboration-api"
    DNS-->>GW: [IP1, IP2] (TTL 5 s)

    Cliente->>RP: GET /api/boards (HTTPS)
    RP->>GW: HTTP /api/boards
    GW->>C1: proxy_pass http://$collab_upstream (IP1)
    C1-->>GW: 200 OK
    GW-->>RP: 200 OK (log: up=IP1:8000 us=200)
    RP-->>Cliente: 200 OK

    Note over C1: docker kill collaboration-api #1 (caída abrupta)
    Cliente->>RP: GET /api/boards (HTTPS)
    RP->>GW: HTTP /api/boards
    GW->>C1: Intenta IP1 (connect_timeout=2s)
    C1--xGW: Connection refused / Timeout
    Note over GW: proxy_next_upstream reintenta sin exponer 502
    GW->>C2: Reintento transparente hacia IP2
    C2-->>GW: 200 OK
    GW-->>RP: 200 OK (log: up=IP1:8000, IP2:8000 us=502, 200)
    RP-->>Cliente: 200 OK (0 % errores 502)

    Note over GW,DNS: Al vencer valid=5s
    GW->>DNS: Re-consulta A record "collaboration-api"
    DNS-->>GW: [IP2] (IP1 retirada automáticamente)
```

## 6. Diagrama de secuencia — P2 (Event Coalescing 50 ms & Write-Behind)

```mermaid
sequenceDiagram
    autonumber
    actor Clients as N Clientes WS (1000–2000 VUs)
    participant WS as pixels-api · ws.rs
    participant State as state.rs (AtomicCanvas + pending_batch)
    participant Ticker as Batch Broadcaster (50 ms · Arc<str>)
    participant Worker as db.rs (mpsc 10k · Write-Behind)
    participant Mongo as pixels-nosqldb (Mongo 7)

    Clients->>WS: Ráfaga PLACE_PIXEL (192 px/s)
    WS->>State: apply_pixel() (lock-free AtomicCanvas)
    State->>State: push(pixel) en pending_batch
    State-->>Worker: try_send(PixelRecord) [no bloqueante]

    loop Cada 50 ms
        Ticker->>State: drain pending_batch
        Ticker->>Ticker: Serializa JSON 1 sola vez -> Arc<str>
        Ticker-->>WS: broadcast_raw_tx.send(Arc<str>)
        WS-->>Clients: 1 trama PIXEL_UPDATED { pixels: [...] } (O(1) clone)
    end

    loop Cada 100 píxeles o 2000 ms
        Worker->>Mongo: bulk flush_batch(batch)
        Mongo-->>Worker: OK (desacoplado del event loop WS)
    end
```
