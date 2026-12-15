# Entrega de Rendimiento, Concurrencia y Pruebas en Vivo — CollaBoard P3

## Contenido del paquete

### 1. `graficas/` (estilo Laboratorio 6, 200 dpi)
- `figura-1-bloqueo-pool-32vus.png`: Bloqueo del pool original (15/15 conexiones `idle in transaction` a 32 VUs).
- `figura-2-comparativa-versiones.png`: Comparativa de throughput y concurrencia sin errores (`Original` vs `Pool 1 CPU` vs `Pool sin tope`).
- `figura-3-rodilla-y-quiebre-boards-p3.png`: Curva completa de 4 paneles (`1 → 3 000` VUs): rodilla de CPU (`150–300` VUs, ~110 req/s) y punto de quiebre (`3 000` VUs, 16,8 % timeouts).
- `figura-4-pixels-ws-rodilla.png` y `figura-5-pixels-ws-cpu-mem.png`: Concurrencia WebSocket de `pixels-api` (Baseline `0 ms` vs Variante `50 ms`, ADR 0019).
- `figura-6-costo-segmentacion-s3.png`: Costo de latencia de las 8 redes S3 (`+0,15 ms` en `p50`).
- `figura-7-s3-matriz-antes-despues.png` y `figura-8-s3-wireshark-antes-despues.png`: Evidencia visual P2 vs P3 de S3 · Network Segmentation.

### 2. `tablas-y-datos/`
- `tablas-rodilla-boards-p3.md` y `resultados-curva-boards-p3.csv`: Tabla completa `1 → 3 000` VUs, cálculo de rodilla, Ley de Utilización, Ley de Little y comparativa contra Lab 6.
- `boards-e2-sin-pausa-corridas.csv` y `boards-e2-comprobaciones-little.csv`: Corridas E2 sin pausa (`Original` hasta fallo en 32 VUs + `Pool` sin tope hasta 2 000 VUs con 0 % error).
- `pixels-ws-resumen.md`: Tablas completas del estudio WebSocket de `pixels-api` y costo de segmentación.

### 3. `scripts-pruebas-en-vivo/`
- Scripts `00` a `06` listos para ejecutar en consola (los de k6 piden VUs por consola), `GUIA-SUSTENTACION.md`, `lab6-p3/` y `pizarra-ws/` (suite k6 lista para correr el barrido WebSocket de `pizarra-api`).

### 4. `diagramas/`
- `vista-capas.P3.png` y `vista-capas.P3.drawio`: Vista de Capas corregida con la subarquitectura interna de todos los componentes.
