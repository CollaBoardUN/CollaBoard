## I1 — Interoperabilidad: Adapter con formato canónico abierto (JSON Canvas 1.0) + contrato OpenAPI 3.1

Responsable: Jhon Prieto · Rama: `p4/i1-interoperabilidad` (sobre `p4/p1-load-balancer`, que ya trae P1 y R4) · ADR: [`0021-interoperabilidad-json-canvas-openapi.md`](../../adr/0021-interoperabilidad-json-canvas-openapi.md) · Sección del informe: **4.4 Interoperabilidad**

### 1. Escenario de interoperabilidad (6 partes) · 4.4.1

| Parte | Contenido |
|---|---|
| **Fuente** | Herramienta externa compatible con el estándar abierto **JSON Canvas 1.0** (p. ej. Obsidian Canvas) o un cliente de integración REST |
| **Estímulo** | Pide **exportar** un tablero de CollaBoard como archivo `.canvas` (`GET /api/canvas/boards/{id}/export?format=jsoncanvas`) o **importar** un `.canvas` hecho fuera (`POST /api/canvas/boards/{id}/import`), y descubre la interfaz en el contrato (`GET /api/canvas/openapi.json`) |
| **Artefacto** | Adaptador de interoperabilidad en `pizarra-api` (`app/adapters/json_canvas.py` + `app/routers/interoperability.py`) y rutas públicas en `gateway` |
| **Entorno** | Operación normal con TLS en el borde (S1), reverse proxy endurecido (S2), redes segmentadas (S3) y RBAC (S5: `viewer` exporta; solo `editor`/`owner` importan) |
| **Respuesta** | El adaptador traduce los elementos internos (rectángulos, círculos, notas, estrellas, trazos, flechas…) a nodos y aristas válidos de JSON Canvas 1.0 y viceversa. Valida el documento, rechaza lo inválido con `422` sin tocar el tablero y, al importar, guarda una versión en `canvas-db` y sincroniza a quienes están conectados |
| **Medida** | **100 %** de conformidad con el esquema JSON Canvas 1.0; ida y vuelta (`exportar → importar → exportar`) que conserva el **100 %** de nodos, coordenadas, colores y textos en **< 100 ms**; contrato **OpenAPI 3.1 válido al 100 %**; `viewer` recibe **`403`** al importar (S5) |

### 2. Limitación en la línea base (Prototipo 3)

En el Prototipo 3 los trazos de un tablero solo existían en el JSON interno de `canvas-db`:

- **Formato cerrado:** `GET /api/canvas/boards/{id}/state` devuelve elementos con un esquema propio (`points` relativos, coordenadas decimales, `fillColor`, `authorId`…). Ninguna herramienta externa puede abrirlo y CollaBoard no puede cargar un diagrama hecho en otra aplicación.
- **Sin contrato:** el gateway no publica ninguna descripción de la API de la Pizarra, así que un integrador no puede descubrir operaciones, tipos de contenido ni errores.
- **Sin rutas:** el gateway solo deja pasar `state` y `versions`, y cualquier `export`/`import` cae en `404`.

Reproducido con el mismo verificador sobre el código de `main` antes del cambio (`git archive`): **0/12 comprobaciones OK**. El contrato y la exportación responden `404` y no hay adaptador ni router ([`evidencia/I1/antes/`](../evidencia/I1/antes/)).

### 3. Tácticas arquitectónicas aplicadas (Bass) · 4.4.2

| Táctica (Bass) | Categoría | Cómo se aplica en CollaBoard |
|---|---|---|
| **Discover service** | Locate | El contrato **OpenAPI 3.1** se publica en una URL fija del gateway (`/api/canvas/openapi.json`). Un integrador descubre ahí las operaciones, los tipos de contenido, los esquemas JSON Schema 2020-12 y los errores. Cada exportación lleva además `Link: <https://jsoncanvas.org/spec/1.0/>; rel="describedby"`, que apunta a la especificación |
| **Tailor interface** | Manage Interfaces | El Adapter agrega una interfaz en formato abierto **sin cambiar** el modelo interno ni la API existente. Negocia el tipo por `Accept` (`application/vnd.jsoncanvas+json` o `application/json`) y ofrece `?extensions=false` para quien solo quiera campos del estándar |
| **Orchestrate** | Manage Interfaces | Importar coordina en un solo paso los servicios internos: PEP de S5 → validación → traducción → copia de seguridad, versión y estado en **una transacción** de `canvas-db` → `sync` a cada navegador conectado. El cliente externo hace una sola llamada |
| **Standardize format** (complementaria) | Formato canónico | JSON Canvas 1.0 es el formato de intercambio. La propiedad de extensión `collaboard` permitida por la especificación guarda lo que el estándar no modela, para que la ida y vuelta sea exacta |

### 4. Patrón aplicado · 4.4.3

**Adapter + Canonical Data Model (formato canónico abierto) + API Contract (OpenAPI 3.1)**

- **Contexto:** la Pizarra guarda sus tableros en un formato interno pensado para el tiempo real (WebSocket y `canvas-db`). Existen herramientas de lienzo que ya hablan un estándar abierto común, JSON Canvas 1.0.
- **Problema:** conectar CollaBoard con cada herramienta por separado (N traductores) o cambiar el modelo interno al de otra aplicación acoplaría la Pizarra a formatos ajenos y rompería a quienes dibujan en vivo.
- **Solución:** un único **Adapter** traduce entre el modelo interno y el **formato canónico** JSON Canvas 1.0. Cualquier herramienta que hable ese estándar interopera sin código nuevo. La interfaz se describe con un **contrato OpenAPI 3.1** que se genera de los mismos modelos pydantic que validan las peticiones, así que no puede quedar desactualizado.
- **Correspondencia de elementos:**

  | CollaBoard (interno) | JSON Canvas 1.0 |
  |---|---|
  | `rectangle`, `circle`, `triangle`, `star`, `sticky` | nodo `text` (`x`, `y`, `width`, `height` enteros, `text`, `color`) |
  | `arrow` / `line` cuyos extremos tocan el punto medio de un lado de dos figuras | **arista** (`fromNode`/`toNode`, `fromSide`/`toSide`, `toEnd: arrow` o `none`, `label`, `color`) |
  | `pencil`, `line`/`arrow` sueltas | nodo `text` con la caja del trazo |
  | (todo lo anterior) | extensión `collaboard: {v: 1, element}` con el elemento original, sin `authorId` |
  | ← nodo `text`/`link`/`file` de otra herramienta | `sticky` con el texto, la URL o la ruta del archivo |
  | ← nodo `group` | `rectangle` sin relleno con su etiqueta |

- **Dónde vive en el código:**
  - `pizarra-module/pizarra-backend/app/adapters/json_canvas.py` (adaptador y modelos del estándar).
  - `pizarra-module/pizarra-backend/app/routers/interoperability.py` (export, import y contrato) y `app/main.py` (montaje).
  - `pizarra-module/pizarra-backend/app/persistence/service.py` (`import_state`: copia, versión y estado en una transacción + `sync`).
  - `gateway/templates/snippets/api-routes.conf.template`, `gateway/templates/10-hardening.conf.template` y `reverse-proxy/templates/10-hardening.conf.template` (rutas y métodos permitidos).
  - `pizarra-module/pizarra-backend/tests/test_interoperability.py` (24 pruebas, incluida la del modo degradado de R4) y `gateway/tests/contract.test.mjs` (rutas del gateway).
  - `interoperability-tests/` (verificador, esquema independiente y archivo de Obsidian) y `Pruebas en vivo/09-i1-interoperabilidad.{ps1,sh}`.

### 5. Decisiones y alternativas

| Decisión | Alternativas descartadas y por qué |
|---|---|
| **JSON Canvas 1.0 como formato canónico** | *Excalidraw:* no tiene especificación abierta y versionada. *SVG:* sirve para ver, pero al importar se pierde qué es nota y qué es conector. *JSON interno con esquema propio:* sigue siendo un formato que solo entiende CollaBoard |
| **Extensión `collaboard` dentro de cada nodo** | *Solo campos estándar:* JSON Canvas no tiene estrellas, triángulos, trazos a mano ni decimales, así que la ida y vuelta perdería información. Las herramientas que no conocen la extensión la ignoran, y `?extensions=false` la quita |
| **Si otra herramienta editó un nodo, mandan los campos estándar** | *Confiar ciegamente en la extensión:* se perderían los cambios hechos en Obsidian (mover, redimensionar, cambiar texto o color) |
| **Importar reemplaza el tablero, con copia de seguridad, en una transacción** | *Fusionar:* los ids externos pueden chocar con los nuestros y el resultado no sería reproducible. *Importar por WebSocket elemento a elemento:* N mensajes, sin atomicidad y sin versión |
| **Contrato público aparte (`/interop/openapi.json`)** | *Publicar el `/openapi.json` completo de FastAPI:* expondría `/internal/*` y rutas que no son públicas |
| **Mismo PEP de S5 (`require_role`)** | *Permisos propios del endpoint:* duplicaría reglas. Con el mismo PEP, `canvas:view` exporta y `canvas:edit` importa, igual que en el resto de la Pizarra |

### 6. Verificación y regresión de seguridad · 4.4.4

El script [`interoperability-tests/i1_jsoncanvas.py`](../../../interoperability-tests/i1_jsoncanvas.py) valida el escenario con un **esquema JSON Canvas 1.0 independiente** del código (`interoperability-tests/schemas/`) y guarda la evidencia en `docs/p4/evidencia/I1/`:

```bash
# 1. En vivo contra el stack (cliente dentro de la red del borde, como las pruebas k6 del P3)
powershell -ExecutionPolicy Bypass -File ".\Pruebas en vivo\09-i1-interoperabilidad.ps1"

# 2. Sin Docker (CI): collaboration-api y pizarra-api reales en memoria
python interoperability-tests/i1_jsoncanvas.py --evidence docs/p4/evidencia/I1/en-proceso

# 3. Línea base: mismo script contra el código del P3
python interoperability-tests/i1_jsoncanvas.py --repo-root <copia-del-P3> --evidence docs/p4/evidencia/I1/antes
```

| Comprobación | Criterio de aceptación | Antes (P3) | Después (P4 en vivo, 2026-12-09, sobre P1 + R4) |
|---|---|---|---|
| I1-01 Configuración | Rutas `export`/`import`/contrato en el gateway, adaptador y router montados | `FAIL` (faltan los 5) | **`OK`** |
| I1-02 Contrato OpenAPI | `openapi: 3.1.0`, rutas públicas, esquemas válidos como JSON Schema 2020-12 | `FAIL` (`404`) | **`OK`** (2 rutas, 10 esquemas) |
| I1-03 Exportar | `200`, `application/vnd.jsoncanvas+json`, `attachment; filename="board-<id>.canvas"` | `FAIL` (`404`) | **`OK`** |
| I1-04 Conformidad | **100 %** de objetos válidos contra el esquema independiente | `FAIL` | **`OK`** (8/8, 0 errores) |
| I1-05 Correspondencia | Cada elemento es un nodo o arista con su texto, color y geometría | `FAIL` | **`OK`** (8 → 7 nodos + 1 arista) |
| I1-06 Negociación | `Accept: application/json` → `200`; `text/html` → `406`; `extensions=false` sin extensión | `FAIL` | **`OK`** |
| I1-07 Ida y vuelta | Exportar → importar → exportar = **mismo documento** | `FAIL` | **`OK`** (100 % de posiciones, tamaños, colores y textos) |
| I1-08 Archivo de Obsidian | Importar y reexportar sin perder nodos ni aristas | `FAIL` | **`OK`** (5 nodos + 3 aristas, 0 pérdidas) |
| I1-09 Estado e historial | `canvas-db` con lo importado y versión «Importado desde JSON Canvas» | `FAIL` | **`OK`** |
| I1-10 RBAC (S5) | `viewer`: exporta `200`, importa **`403`**; no miembro `404`; sin token `401` | `FAIL` | **`OK`** |
| I1-11 Robustez | 7 documentos inválidos → `422`, `text/plain` → `415`, tablero intacto | `FAIL` | **`OK`** |
| I1-12 Tiempo | Mediana de la ida y vuelta completa < **100 ms** (15 corridas + 1 de calentamiento) | `FAIL` | **`OK`** (mediana **73,0 ms**, mín 59,2, máx 103,4) |
| Pruebas unitarias | `pytest` de `pizarra-backend` en SQLite y PostgreSQL | 116 | **140 OK** en los dos (116 de la base P1 + R4 y 24 nuevas) |
| Convivencia con R4 | PDP caído: exportar sigue en solo lectura, importar falla cerrado | — | **`OK`**: exportar `200` + `X-Authz-Degraded: true`; importar `503` + `Retry-After: 5`, tablero intacto |

**Cómo se mide I1-12.** El cronómetro cubre la ida y vuelta completa por HTTPS: exportar, importar en un tablero nuevo y volver a exportar, pasando por `reverse-proxy` → `gateway` → `pizarra-api`. Una ida y vuelta que no devuelve el mismo documento cuenta como infinita. Igual que en las pruebas k6 del P3, el cliente corre en un contenedor dentro de la red del borde, para que el tiempo no incluya el reenvío de puertos de Docker Desktop en Windows (desde el host la misma prueba sumaba unos 30 ms por petición). Las pausas que respetan el límite de 30 peticiones/s de S2 quedan fuera del cronómetro. En el mismo momento se mide `GET /state`, un endpoint que ya existía en el P3, como referencia de la carga del equipo (mediana 9,7 ms). El adaptador en sí tarda menos de 0,3 ms con 8 objetos; el resto es `canvas-db` y la consulta al PDP. Con el portátil saturado (CPU > 90 %) la misma prueba subió a unos 220 ms, pero `GET /state` también subió 4 veces, así que la cifra oficial se tomó con el equipo en reposo.

**Regresión de seguridad (2026-12-09, sobre la rama `p4/p1-load-balancer` con P1 + R4).** S5 se comprueba dentro del propio escenario (I1-10). Además se volvió a correr:

| Prueba | Resultado |
|---|---|
| `security-tests/s5_rbac.py` (en proceso) | **Todas las comprobaciones OK** |
| `gateway/tests/contract.test.mjs` (banco de CI: reverse-proxy + api-gateway) | **124/124 OK**, incluidos los 4 casos nuevos: `export`, `import` y el contrato se reescriben bien, y `POST /api/canvas/openapi.json` → `405` con `Allow: GET, HEAD` |
| `security-tests/s2_proxy.mjs` contra el stack | **41/41** ataques bloqueados o normalizados, controles 5/5 y 28/28 rechazos sin llegar al upstream (`us=-` en el log), incluido E04 (ráfaga de 300 `GET /login`) |

### 7. Preguntas clave para sustentación

1. **¿Por qué JSON Canvas y no un JSON propio?** Porque interoperar es hablar el idioma de los demás. JSON Canvas 1.0 es una especificación abierta (MIT) que ya usan otras herramientas, y con un solo Adapter CollaBoard queda conectado con todas ellas.
2. **¿Cómo logran una ida y vuelta del 100 % si el estándar no tiene estrellas ni decimales?** La especificación permite propiedades extra. Cada nodo lleva `collaboard.element` con el elemento original, las herramientas que no lo conocen lo ignoran, y al volver a CollaBoard se recupera exacto. Si alguien lo editó en Obsidian, mandan los campos estándar.
3. **¿Qué pasa si importan un archivo malicioso o roto?** Se valida antes de tocar nada: tipos de nodo, enteros, colores, ids únicos, aristas a nodos existentes y los mismos topes del WebSocket (5000 elementos, 5000 caracteres). Responde `422` con el campo exacto y el tablero queda intacto (I1-11).
4. **¿Importar rompe a quien está dibujando en ese momento?** No. Se hace con el candado del tablero, como restaurar una versión: primero se guarda en `canvas-db` y luego se envía `sync` a cada navegador. Además queda una copia «Antes de importar JSON Canvas» para deshacer.
5. **¿Cómo descubre un integrador la API?** En `GET /api/canvas/openapi.json` (OpenAPI 3.1, táctica *Discover service*). Solo describe esta interfaz, no la API interna.
