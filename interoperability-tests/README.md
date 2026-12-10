# Pruebas de Interoperabilidad — CollaBoard (Prototipo 4)

Verificador automático del escenario **I1** (estándar abierto JSON Canvas 1.0 + contrato OpenAPI 3.1). Imprime `OK` / `FAIL` por comprobación, mide la respuesta y, con `--evidence DIR`, guarda la evidencia.

| Escenario | Patrón | Script | Responsable |
|---|---|---|---|
| **I1** | Adapter con formato canónico abierto (JSON Canvas 1.0) + contrato de API (OpenAPI 3.1) | [`i1_jsoncanvas.py`](i1_jsoncanvas.py) | Jhon Prieto |

## Archivos

| Archivo | Para qué |
|---|---|
| [`i1_jsoncanvas.py`](i1_jsoncanvas.py) | Las 12 comprobaciones `I1-01`…`I1-12` (ver el encabezado del script) |
| [`schemas/jsoncanvas-1.0.schema.json`](schemas/jsoncanvas-1.0.schema.json) | Esquema JSON Schema 2020-12 escrito desde la especificación: es el oráculo **independiente** del código de `pizarra-api` |
| [`fixtures/externo-obsidian.canvas`](fixtures/externo-obsidian.canvas) | Archivo con la forma que produce Obsidian Canvas (grupo, texto, enlace, archivo, aristas con y sin lado, colores predefinidos) |
| [`requirements.txt`](requirements.txt) | Dependencias del verificador |

## Ejecución

```bash
pip install -r interoperability-tests/requirements.txt

# 1. Contra el stack desplegado (docker compose up -d --build): HTTPS por reverse-proxy -> gateway.
#    El script de "Pruebas en vivo" corre el cliente en un contenedor dentro de la red del borde
#    (como las pruebas k6 del P3) y guarda la evidencia oficial en docs/p4/evidencia/I1/despues:
./Pruebas\ en\ vivo/09-i1-interoperabilidad.sh      # o el .ps1 en Windows
#    Desde el host también funciona, pero el tiempo de I1-12 incluye el reenvío de puertos de Docker Desktop:
python interoperability-tests/i1_jsoncanvas.py --mode live --base https://localhost:8443 --ca gateway/certs/ca.crt

# 2. En proceso, sin Docker (collaboration-api y pizarra-api reales en memoria, como S5)
pip install -r colaboracion-module/requirements-dev.txt -r pizarra-module/pizarra-backend/requirements-dev.txt
python interoperability-tests/i1_jsoncanvas.py --evidence docs/p4/evidencia/I1/en-proceso

# 3. Solo la configuración (rutas del gateway y router), sin ejecutar nada
python interoperability-tests/i1_jsoncanvas.py --check-config-only

# 4. Línea base: el mismo script contra el código del P3 (git archive de main antes de I1)
python interoperability-tests/i1_jsoncanvas.py --repo-root <copia-del-P3> --evidence docs/p4/evidencia/I1/antes
```

Con `--evidence` se generan `i1-salida.txt`, `i1-resumen.json`, `i1-reporte.md`, el contrato `contrato-openapi.json` y tres archivos `.canvas` que se pueden abrir directamente en Obsidian Canvas.
