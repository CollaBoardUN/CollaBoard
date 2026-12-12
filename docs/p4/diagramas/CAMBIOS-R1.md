# Integración de vistas P4 — R1 (Cristian)

Color de escenario: morado `#7C3AED`.

- **C&C:** `collaboration-api` depende de almacén lógico `BoardDB`; primario y `board-db-replica` conectados por WAL streaming. Cliente selecciona destino read-write.
- **Despliegue:** dos contenedores PostgreSQL 16 y dos volúmenes persistentes distintos en `net-board`; no exponer puertos al host. Primario emite WAL a standby; `collaboration-api` tiene conectividad a ambos en net-board.
- **Capas:** en Data Tier, `PostgreSQL Primary`, `Hot Standby`, `WAL` y `sync commit`; Logic Tier incluye `SQLAlchemy pool_pre_ping` y conmutación read-write.
- **Descomposición:** subfunción técnica «Replicar y recuperar persistencia de tableros» bajo persistencia de colaboración, sin alterar funciones de negocio.
- **Secuencia:** commit sincrónico → WAL confirmado → pérdida del primario → fencing verificado → `pg_promote` → nueva conexión read-write → API responde.

Mantener la autoría y el contenido de P1, P2, R2, R3, R4 e I1 intactos; incorporar solo estos elementos al diagrama maestro, evitando reemplazar las vistas integradas del equipo. El script de prueba implementa promoción supervisada, no failover HA autónomo.
