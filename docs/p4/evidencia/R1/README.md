# Evidencia R1 — Cristian

Esta carpeta contiene resultados **reales** del laboratorio R1 ejecutado el 12/12/2026.

Guardar:
- `r1-prepare-*.json`: subred autorizada para WAL.
- `r1-standby-*.json`: estado standby.
- `r1-synchronous-*.json`: confirmación `sync`/`remote_apply`.
- `r1-failover-*.json`: lectura de registro antes/después y RTO SQL, y API si se habilitó.
- `s4-regresion-salida.txt`: salida real de JWT/refresh/logout de la nueva arquitectura.
- `antes/`: incidencia reproducible del primario único P3 (separada de datos simulados).

La rama `p4/p1-load-balancer` tiene evidencia previa S4 `10/10` en `docs/p4/evidencia/seguridad/s4-salida.txt`. La regresión S4 posterior a R1 se ejecutó en el laboratorio y obtuvo **10/10 OK**; ver JSON actual.

## Ejecuciones actuales (12/12/2026)

- Baseline P3 sin réplica: indisponibilidad observada, reinicio manual requerido — **OK**.
- `board-db-replica`: sincronía `streaming|sync`, `remote_apply` — **OK**.
- Inyección de caída con promoción supervisada: **OK**; RPO observado **0 registros de prueba perdidos**.
- RTO SQL: **0.658 s**; RTO REST GET/POST: **0.817 s** (meta ≤ 15 s) — **OK**.
- S4 posterior al despliegue R1: **10/10 OK**.

Archivos de evidencia:

- `docs/p4/evidencia/R1/r1-baseline-20261212T190416Z.json`
- `docs/p4/evidencia/R1/r1-standby-20261212T191013Z.json`
- `docs/p4/evidencia/R1/r1-synchronous-20261212T191038Z.json`
- `docs/p4/evidencia/R1/r1-s4-regression-20261212T191558Z.json`
- `docs/p4/evidencia/R1/r1-failover-20261212T191758Z.json`

- `docs/p4/evidencia/R1/s4-regresion-salida.txt`

Estas cifras corresponden a una ejecución en laboratorio, no al comportamiento garantizado en producción.
