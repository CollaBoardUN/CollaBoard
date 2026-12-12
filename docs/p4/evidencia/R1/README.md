# Evidencia R1 — Cristian

Se crea esta carpeta para incluir resultados **reales** después de ejecutar el script sobre el P4 integrado. Sin mediciones aún.

Guardar:
- `r1-prepare-*.json`: subred autorizada para WAL.
- `r1-standby-*.json`: estado standby.
- `r1-synchronous-*.json`: confirmación `sync`/`remote_apply`.
- `r1-failover-*.json`: lectura de registro antes/después y RTO SQL, y API si se habilitó.
- `s4-regresion.txt`: salida real de JWT/refresh/logout de la nueva arquitectura.
- `antes/`: incidencia reproducible del primario único P3 (separada de datos simulados).

La rama `p4/p1-load-balancer` tiene evidencia previa S4 `10/10` en `docs/p4/evidencia/seguridad/s4-salida.txt`. Eso **no es** todavía la regresión S4 posterior a R1: repetir tras integrar.

## Ejecuciones actuales

No hay datos experimentales aquí por diseño. El comando `status` demuestra replicación activa; `failover --lab-only --api` genera mediciones de RPO y RTO; `s4` genera regresión de 10 casos. Los archivos de evidencia se escriben solo cuando las pruebas realmente se ejecutan.
