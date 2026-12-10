# Cambios en las 4 vistas arquitectónicas — I1 (Interoperabilidad: JSON Canvas 1.0 + OpenAPI 3.1)

**Responsable:** Jhon Prieto · **Color en Draw.io:** Azul (`#1F5FD6`) · **Rama:** `p4/i1-interoperabilidad` · **ADR:** [`0021`](../../adr/0021-interoperabilidad-json-canvas-openapi.md)

Cada vista parte de la del Prototipo 3 y agrega **en azul** solo lo de I1. Todas las celdas nuevas tienen id `i1-*`, así que al integrar con otros escenarios se identifican sin chocar.

### Archivos `.drawio` de esta carpeta

| Archivo | Base usada |
|---|---|
| [`vista-cc.P4-I1.drawio`](vista-cc.P4-I1.drawio) | C&C del P3 con `reverse-proxy` y `gateway` separados (corrección de línea base de `CAMBIOS-P1.md`), sin las réplicas de P1 |
| [`vista-despliegue.P4-I1.drawio`](vista-despliegue.P4-I1.drawio) | `docs/p3/diagramas/finales/vista-despliegue.P3.drawio` |
| [`vista-capas.P4-I1.drawio`](vista-capas.P4-I1.drawio) | `docs/p3/diagramas/finales/vista-capas.P3.drawio` |
| [`vista-descomposicion.P4-I1.drawio`](vista-descomposicion.P4-I1.drawio) | `docs/p3/diagramas/por-escenario/vista-descomposicion.S5.drawio` (lo de S5 pasa a negro: ya es parte del P3) |
| [`secuencia-I1-jsoncanvas.drawio`](secuencia-I1-jsoncanvas.drawio) | Nuevo: secuencia del escenario (descubrir, exportar, importar y viewer → 403) |

---

## 1. Vista C&C

- Componente externo **`«external» Herramienta JSON Canvas 1.0`** (Obsidian · cliente REST) fuera del límite del sistema, junto al Browser.
- Conector azul con interfaz requerida/provista hacia **`reverse-proxy`**: `HTTPS · JSON Canvas 1.0 (.canvas) · contrato OpenAPI 3.1`. Entra por el mismo borde TLS que el navegador (S1, S2).
- Dentro de **`pizarra`**, el subcomponente **`«Adapter» json_canvas`**.
- En el conector `gateway → pizarra` (`REST + WebSocket`), la anotación de las rutas nuevas: `/export · /import · /openapi.json`.

## 2. Vista de Despliegue

- En la red **`edge`**, una nota con la entrada externa: herramientas JSON Canvas y clientes REST llegan por **HTTPS :8443**, y el contrato solo admite `GET, HEAD` (mapa de métodos de S2).
- En la red **`app`**, las rutas que publica el gateway hacia `pizarra-api:8000`:
  - `GET /api/canvas/boards/{id}/export` → `/boards/{id}/export`
  - `POST /api/canvas/boards/{id}/import` → `/boards/{id}/import`
  - `GET /api/canvas/openapi.json` → `/interop/openapi.json`
- En el nodo **`pizarra-api`**, el artefacto **`«Adapter» json_canvas`**.
- No cambian contenedores, puertos ni redes: las 8 zonas de S3 quedan iguales. `pizarra-api` sigue sin salida a Internet, porque el archivo `.canvas` viaja en la petición y no se descarga nada de fuera.

## 3. Vista de Capas

- **Logic Tier · `pizarra`:** la fila superior se divide en `API REST y WebSocket` y el módulo nuevo **`«Adapter» JSON Canvas 1.0`** (`adapters/json_canvas.py` + `routers/interoperability.py`), que usa (`Allow to use`) a **`Permisos PEP`**: los endpoints pasan por el mismo `require_role` de S5.
- **Communication Tier:** nota azul con los cambios de `api-routes.conf` (rutas `export|import` y contrato) y de `10-hardening.conf` (`GET, HEAD` en `gateway` y `reverse-proxy`).
- No hay dependencias nuevas entre capas: el adaptador usa la persistencia que ya existía (`persistence/service.py`, `import_state`).

## 4. Vista de Descomposición

- Bajo **Tableros y colaboración → `pizarra-api`**, la nueva responsabilidad **«Exportar e importar lienzo (JSON Canvas 1.0 · OpenAPI 3.1)»**, junto a *Lienzo*, *Sincronización* y *Caché de decisiones (PEP)*.

---

## 5. Diagrama de secuencia — I1

```mermaid
sequenceDiagram
    autonumber
    actor Ext as Herramienta JSON Canvas 1.0
    participant RP as reverse-proxy (TLS, S2)
    participant GW as gateway
    participant PZ as pizarra-api «Adapter» json_canvas
    participant PDP as collaboration-api (PDP S5)
    participant DB as canvas-db
    participant WS as Navegadores (WebSocket)

    Note over Ext,PZ: Caso A · Discover service + exportar
    Ext->>RP: GET /api/canvas/openapi.json (HTTPS)
    RP->>GW: proxy (solo GET, HEAD)
    GW->>PZ: rewrite /interop/openapi.json
    PZ-->>Ext: 200 OpenAPI 3.1.0
    Ext->>PZ: GET /api/canvas/boards/{id}/export · Accept: application/vnd.jsoncanvas+json
    PZ->>PDP: canvas:view (caché PEP)
    PDP-->>PZ: viewer | editor | owner
    PZ->>DB: leer estado
    PZ->>PZ: to_json_canvas()
    PZ-->>Ext: 200 .canvas (Content-Disposition, Link describedby, Vary Accept)

    Note over Ext,WS: Caso B · importar (Orchestrate)
    Ext->>PZ: POST /api/canvas/boards/{id}/import
    PZ->>PDP: canvas:edit
    PDP-->>PZ: editor
    PZ->>PZ: validar JSON Canvas 1.0 + from_json_canvas() (inválido → 422)
    PZ->>DB: 1 transacción: copia + versión «Importado desde JSON Canvas» + estado
    PZ->>WS: sync + saved
    PZ-->>Ext: 200 {nodes, edges, seq, version, backup}

    Note over Ext,PDP: Caso C · viewer importa
    Ext->>PZ: POST …/import (viewer)
    PZ->>PDP: canvas:edit
    PDP-->>PZ: viewer
    PZ-->>Ext: 403 (canvas-db y la sala no se tocan)
```
