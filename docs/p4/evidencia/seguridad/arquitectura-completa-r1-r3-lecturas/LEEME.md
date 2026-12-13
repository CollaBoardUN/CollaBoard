# Regresión S1–S5 · arquitectura completa con lecturas en el standby

Misma configuración B de `docs/p4/fragmentos/S1-S5-regresion-seguridad.md` (R1 síncrono +
R3 + `collaboration-api` ×3), más el overlay `docker-compose.read-replicas.yml`: los `GET`
de `collaboration-api` se reparten entre `board-db` y `board-db-replica` (ADR 0027).
Configuración de seguridad normal (sin los overrides del banco de rendimiento).

- Proyecto: `p4r1sec`. `COMPOSE_FILE=docker-compose.yml:notifications-module/compose.gateway.yml:r1/compose.replication.yml:docker-compose.r3.yml:docker-compose.read-replicas.yml`.
- R1 preparado con los mismos pasos SQL de `reliability-tests/r1_replication_failover.py`
  (`prepare-primary`, `start-standby`, `enable-sync`), ejecutados a mano para no escribir en
  la evidencia de R1: ver `r1-preparacion/`.
- `resumen.md` muestra el commit `2cb22ce`: la corrida se hizo con el árbol de trabajo que
  contiene los cambios de `colaboracion-module/app/{config.py,database.py}` y el overlay,
  confirmados después en la misma rama.

Resultado: S1 12/12, S2 46/46, S3 46/46, S4 10/10, S5 11/11 (**125/125**).
