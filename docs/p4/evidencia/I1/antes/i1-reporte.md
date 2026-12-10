# Evidencia I1 — Interoperabilidad JSON Canvas 1.0 + OpenAPI 3.1

- **Fecha (UTC):** `2026-12-09T14:07:45.176417+00:00`
- **Modo:** `inprocess` · **Código bajo prueba:** `p3-base`
- **Resultado global:** `FAIL` (0/12)

| ID | Comprobación | Resultado | Medida |
|---|---|---|---|
| `I1-01` | Configuración: rutas JSON Canvas y contrato en gateway, adaptador y router en pizarra-api | `FAIL` | falta: gateway_export_import, gateway_contrato, gateway_allow_405, adaptador, router_montado |
| `I1-02` | Contrato OpenAPI 3.1 publicado | `FAIL` | HTTP 404 |
| `I1-03` | Exportar el tablero como archivo .canvas | `FAIL` | HTTP 404, Content-Type=application/json, Content-Disposition=-, 41.2 ms |
| `I1-04` | Conformidad con JSON Canvas 1.0 | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-05` | Correspondencia elemento a elemento | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-06` | Negociación de contenido | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-07` | Ida y vuelta exportar -> importar -> exportar | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-08` | Importar un archivo de otra herramienta | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-09` | Estado e historial tras importar | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-10` | RBAC de S5 en exportar e importar | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-11` | Rechazo de documentos inválidos | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
| `I1-12` | Tiempo de la ida y vuelta | `FAIL` | no hay endpoint de exportación (sin interoperabilidad) |
