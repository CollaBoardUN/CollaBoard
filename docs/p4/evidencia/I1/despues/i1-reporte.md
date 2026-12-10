# Evidencia I1 — Interoperabilidad JSON Canvas 1.0 + OpenAPI 3.1

- **Fecha (UTC):** `2026-12-09T23:16:04.213343+00:00`
- **Modo:** `live` · **Código bajo prueba:** `CollaBoard`
- **Resultado global:** `OK` (12/12)

| ID | Comprobación | Resultado | Medida |
|---|---|---|---|
| `I1-01` | Configuración: rutas JSON Canvas y contrato en gateway, adaptador y router en pizarra-api | `OK` | todo presente |
| `I1-02` | Contrato OpenAPI 3.1 publicado en /api/canvas/openapi.json | `OK` | openapi=3.1.0, rutas=2, esquemas=10, validación=estructural + JSON Schema 2020-12 |
| `I1-03` | Exportar el tablero como archivo .canvas | `OK` | HTTP 200, Content-Type=application/vnd.jsoncanvas+json, Content-Disposition=attachment; filename="board-1613f536-3261-4c9b-a046-c151dc03a0af.canvas", 12.0 ms |
| `I1-04` | Conformidad con el esquema JSON Canvas 1.0 (oráculo independiente) | `OK` | 8/8 objetos conformes, 0 errores |
| `I1-05` | Correspondencia: cada elemento es un nodo o una arista con su texto, color y geometría | `OK` | 8 elementos -> 7 nodos + 1 aristas |
| `I1-06` | Negociación de contenido y modo estándar puro | `OK` | Accept JSON -> 200 application/json; Accept HTML -> 406; extensions=false -> 200, sin extensión=True |
| `I1-07` | Ida y vuelta: exportar -> importar en otro tablero -> exportar da el mismo documento | `OK` | import HTTP 200; documentos idénticos=True (7 nodos, 1 aristas: 100 % de posiciones, tamaños, colores y textos) |
| `I1-08` | Archivo de otra herramienta (Obsidian Canvas): importar y reexportar sin pérdida | `OK` | import HTTP 200 (5 nodos, 3 aristas -> 8 elementos); reexportado: 5 nodos, 3 aristas; 0 pérdidas |
| `I1-09` | Estado e historial: el tablero destino quedó con lo importado y su versión | `OK` | 8 elementos en CanvasDB; versiones=['Importado desde JSON Canvas'] |
| `I1-10` | RBAC de S5 intacto: viewer exporta pero no importa; no miembro 404; sin token 401 | `OK` | viewer exporta=200, viewer importa=403, editor importa=200, no miembro exporta=404, no miembro importa=404, sin token exporta=401, sin token importa=401 |
| `I1-11` | Robustez: documentos inválidos -> 422, tipo ajeno -> 415, tablero intacto | `OK` | nodo text sin texto=422, tipo de nodo desconocido=422, coordenada no entera=422, color inválido=422, arista a nodo inexistente=422, id repetido=422, JSON mal formado=422, Content-Type text/plain=415; tablero intacto=True |
| `I1-12` | Ida y vuelta completa (exportar + importar + exportar) en < 100 ms | `OK` | mediana=73.0 ms, mín=59.2 ms, máx=103.4 ms (15 corridas, 8 objetos; referencia GET /state del P3: mediana=9.7 ms) |
