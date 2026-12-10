# ADR 0021 · Interoperabilidad de la Pizarra con el estándar abierto JSON Canvas 1.0 y un contrato OpenAPI 3.1

- **Estado:** aceptada · **Fecha:** 2026-12-09 · **Escenario:** P4 · I1 Interoperabilidad — Adapter con formato canónico abierto (Jhon Prieto)

## Contexto

En el Prototipo 3 cada tablero de la Pizarra vive en `canvas-db` como una lista de elementos con un esquema propio (`rectangle`, `circle`, `triangle`, `star`, `sticky`, `pencil`, `line`, `arrow`, con coordenadas decimales, `points` relativos, `fillColor`/`strokeColor` y `authorId`). Ese formato tiene tres límites para la interoperabilidad:

1. **Nadie más lo entiende.** `GET /api/canvas/boards/{id}/state` devuelve el JSON interno y ninguna herramienta externa (Obsidian Canvas, editores y visores de JSON Canvas) puede abrir un tablero de CollaBoard. Al revés tampoco: no hay forma de traer un diagrama hecho en otra aplicación.
2. **No hay contrato publicado.** El gateway no publica el `/openapi.json` de `pizarra-api` (y no debe: describe también `/internal/*`), así que un integrador no tiene cómo descubrir qué operaciones, tipos de contenido y errores ofrece el servicio.
3. **El gateway solo publica** `state` y `versions` bajo `/api/canvas/boards/{id}/…`: cualquier ruta nueva cae en el `404` por defecto.

Restricciones que hay que respetar: S1 (todo por HTTPS en `reverse-proxy`), S2 (métodos permitidos por ruta, cuerpo limitado, sin cabeceras que filtren el backend), S3 (`pizarra-api` sigue sin salida a Internet), S5 (RBAC con PDP en `collaboration-api` y PEP en `pizarra-api`) y que el cambio no rompa a quienes ya trabajan en el mismo tablero por WebSocket.

## Decisión

Agregar a `pizarra-api` un **Adapter** entre el modelo interno y el **formato canónico abierto JSON Canvas 1.0**, y publicar la interfaz con un **contrato OpenAPI 3.1** descubrible a través del gateway.

1. **Adaptador puro** — `pizarra-module/pizarra-backend/app/adapters/json_canvas.py`:
   - `to_json_canvas(elements)`: cada figura es un nodo `text` (posición y tamaño en enteros, texto y color). Una flecha o línea cuyos extremos caen en el punto medio de un lado de dos figuras es una **arista** (`fromNode/toNode`, `fromSide/toSide`, `fromEnd/toEnd`, `label`, `color`). Los demás trazos (lápiz, líneas sueltas) son nodos con su caja.
   - `from_json_canvas(document, author_id)`: valida el documento con modelos pydantic (unión discriminada `text | file | link | group`, enteros estrictos, `width/height > 0`, colores `#RRGGBB` o `"1"`–`"6"`, ids únicos, aristas que apuntan a nodos existentes y los mismos topes de la Pizarra: 5000 elementos, 5000 caracteres) y lo traduce a elementos internos. Los nodos de otra herramienta se vuelven notas (`sticky`) y los grupos, rectángulos con su etiqueta. Cada elemento pasa por el mismo `clean_element` que filtra lo que llega por WebSocket.
   - **Ida y vuelta sin pérdida:** cada nodo y arista lleva la propiedad de extensión `collaboard: {v: 1, element: …}` con el elemento original (sin `authorId`). La especificación permite propiedades adicionales y las herramientas que no la conocen la ignoran. Si otra herramienta movió, redimensionó, cambió el texto o el color de un nodo, mandan los campos estándar.
   - `?extensions=false` exporta **solo** campos del estándar, para quien no quiera datos ajenos a la especificación.
2. **Endpoints** — `app/routers/interoperability.py`:
   - `GET /boards/{id}/export?format=jsoncanvas` (PEP `require_role(viewer)` = `canvas:view`). Hace negociación de contenido por `Accept` (`application/vnd.jsoncanvas+json` o `application/json`, si no `406`) y responde con `Content-Disposition: attachment; filename="board-<id>.canvas"`, `Link: <https://jsoncanvas.org/spec/1.0/>; rel="describedby"`, `Vary: Accept`, `Cache-Control: no-store` y `X-Canvas-Seq`.
   - `POST /boards/{id}/import` (PEP `require_role(editor)` = `canvas:edit`). Acepta los dos tipos (otro `Content-Type` → `415`) y responde `422` con la ruta exacta del campo inválido. Reemplaza el tablero con el **mismo protocolo que restaurar una versión**: bajo el candado del tablero guarda una copia de seguridad (`"Antes de importar JSON Canvas"`, solo si el tablero no estaba vacío), una versión con lo importado (`"Importado desde JSON Canvas"`) y el estado nuevo **en una sola transacción**, y solo entonces envía `sync` a cada navegador conectado.
   - `GET /interop/openapi.json`: contrato **OpenAPI 3.1.0** generado de los mismos modelos del código, solo con estas dos operaciones y con las rutas públicas (`/api/canvas/boards/{board_id}/…`). El resto de la API interna no se publica.
3. **Gateway** (`gateway/templates/snippets/api-routes.conf.template`, `gateway/templates/10-hardening.conf.template` y `reverse-proxy/templates/10-hardening.conf.template`):
   - La expresión de `/api/canvas/boards/<id>/…` admite `export` e `import`.
   - `location = /api/canvas/openapi.json` publica el contrato con `limit_except GET` y un `limit_req` propio.
   - El mapa de métodos de S2 declara `GET, HEAD` para esa ruta, así un `POST` recibe `405` con `Allow` correcto en los dos proxies.
4. **Verificación** — `interoperability-tests/i1_jsoncanvas.py`: 12 comprobaciones `OK/FAIL` contra un **esquema JSON Canvas 1.0 independiente** del código (`interoperability-tests/schemas/jsoncanvas-1.0.schema.json`) y un archivo con la forma de Obsidian Canvas (`fixtures/externo-obsidian.canvas`), en proceso (CI, sin Docker) o contra el stack (`--mode live`).

## Alternativas descartadas

- **Publicar el JSON interno con un esquema propio:** sigue siendo un formato que solo entiende CollaBoard. El escenario pide interoperar con herramientas que ya existen, no que adopten el nuestro.
- **Excalidraw (`.excalidraw`) o SVG:** Excalidraw no tiene una especificación abierta y versionada (su formato cambia con la aplicación). SVG sirve para ver, pero al volver a importarlo se pierde la semántica (qué es nota, qué es conector). JSON Canvas 1.0 es una especificación abierta (MIT), pequeña, con nodos y aristas, igual a lo que dibuja la Pizarra.
- **Exportar solo campos estándar, siempre:** JSON Canvas no tiene estrellas, triángulos, trazos a mano ni decimales. Exportar solo eso haría imposible el criterio de ida y vuelta al 100 %. La extensión `collaboard` resuelve las dos cosas, y `?extensions=false` sigue disponible.
- **Publicar en el gateway el `/openapi.json` completo de FastAPI:** expondría `/internal/*` y el resto de rutas que no son públicas. El contrato público se genera aparte y solo con la interfaz de interoperabilidad.
- **Importar fusionando con lo que ya hay en el tablero:** los ids de otra herramienta pueden chocar con los nuestros y el resultado no sería reproducible. Se reemplaza, como al restaurar una versión, con copia de seguridad para deshacer.
- **Importar elemento por elemento por WebSocket:** son N mensajes, no es atómico y no deja versión en el historial. El endpoint `POST` es una sola operación transaccional.
- **Cabecera `Server-Timing` para medir el tiempo del servidor:** S2 ya oculta cabeceras que revelan detalles del backend, como `X-Runtime` (`proxy-sanitize.conf`). Agregar una de tiempos iría en contra de esa decisión, así que el tiempo se mide desde el cliente.

## Consecuencias

- (+) Un tablero de CollaBoard se abre en cualquier herramienta compatible con JSON Canvas 1.0, y un `.canvas` externo se trae a CollaBoard. Al exportar, importar y volver a exportar se obtiene **el mismo documento** (100 % de nodos, posiciones, tamaños, colores y textos).
- (+) Un integrador descubre la interfaz en `GET /api/canvas/openapi.json` (OpenAPI 3.1, JSON Schema 2020-12) sin ver la API interna.
- (+) S5 se aplica sin cambios: el endpoint usa el mismo PEP (`require_role`) que el resto de la Pizarra. `viewer` exporta pero no importa (`403`), un no miembro recibe `404` y sin token `401`. Con R4 (circuit breaker del PEP, ya en la rama del equipo), si el PDP cae la exportación sigue en solo lectura con `X-Authz-Degraded: true` y la importación responde `503` con `Retry-After: 5` sin tocar el tablero (prueba `test_r4_pdp_caido_exportar_degrada_e_importar_falla_cerrado`). Por eso la exportación copia a su respuesta las cabeceras que pone el PEP.
- (+) Importar se puede deshacer desde el historial de versiones, y los navegadores conectados ven el cambio al instante.
- (−) La extensión `collaboard` hace el archivo más grande (guarda el elemento original). Para compartir solo el estándar existe `?extensions=false`.
- (−) Las figuras sin equivalente (estrella, triángulo, círculo, lápiz) se ven en otras herramientas como nodos de texto rectangulares. La forma exacta solo se recupera al volver a CollaBoard.
- (−) Importar escribe varias filas en `canvas-db` (copia, versión y estado). Su tiempo depende sobre todo de la base de datos y de la consulta al PDP, no de la traducción (el adaptador tarda menos de 0,3 ms con 8 objetos).
