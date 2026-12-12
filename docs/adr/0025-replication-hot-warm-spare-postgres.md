# ADR 0025 — R1: PostgreSQL Primary + Hot/Warm Spare mediante WAL Streaming

**Responsable:** Cristian Camilo García Palacios
**Estado:** Patrón implementado y verificado en laboratorio el 12/12/2026 (RPO de prueba = 0, RTO REST = 0.817 s, S4 = 10/10). No es un gestor HA con failover desatendido.
**Prototipo:** P4, atributo Confiabilidad/Disponibilidad, escenario R1.

## Contexto y requisito

P3 disponía de una sola instancia `board-db`; su pérdida hacía indisponible la persistencia de tableros, miembros e invitaciones. P4 exige Replication Pattern (Hot/Warm/Cold Spare). El reparto fija `RPO=0` para transacciones confirmadas y `RTO<=15s` para la disponibilidad de la API; no deben afirmarse sin pruebas reales.

## Decisión

Agregar `board-db-replica` en la misma red aislada `net-board`, con PostgreSQL 16, `pg_basebackup -R`, `hot_standby=on`, `wal_level=replica`, `max_wal_senders=5`, y replicación WAL `application_name=board_standby`. Tras comprobar `pg_stat_replication` en streaming, activar **synchronous_standby_names = FIRST 1 (board_standby)** y **synchronous_commit=remote_apply**. Esto hace que el primario no confirme escrituras si no llega a aplicar el commit en la réplica sincronizada: se favorece RPO=0 frente a disponibilidad de escritura durante pérdida de standby.

Configurar SQLAlchemy/psycopg únicamente cuando `BOARD_DB_R1_ENABLED=true`: multi-host `board-db,board-db-replica`, `target_session_attrs=read-write`, `connect_timeout=2`, `pool_pre_ping=true`; usar conexiones nuevas tras desconexión. Para la demostración, detener el primario de manera comprobable y promover la réplica por `pg_promote()`. No regresar el primario antiguo sin reconstrucción o `pg_rewind`.

## Alternativas

- Replicación asíncrona: menor costo de escritura, pero **no garantiza RPO=0**.
- Backup periódico o Cold Spare: RTO mayor y posibilidad de pérdida tras último respaldo.
- Patroni/etcd y fencing/quórum: alta disponibilidad más completa y menor riesgo de split-brain, pero requiere infraestructura adicional y coordinación entre componentes.

## Tácticas arquitectónicas (Bass)

- Detect Faults: `pg_isready`, consulta del estado de replicación, heartbeat y sondeo de disponibilidad.
- Recover from Faults: Hot/Warm Spare, State Resynchronization (WAL) y Promoción controlada de la réplica.
- Prevent Faults: restringir acceso WAL a `net-board`, comprobar fencing antes de promoción y negar afirmaciones RPO=0 sin réplica síncrona.

## Consecuencias, riesgos y límites

- Ventaja: mantener datos confirmados cuando el primario desaparece y permitir lecturas/escrituras en la réplica promovida.
- Coste: dos volúmenes y dos contenedores; mayor latencia de commits; si la réplica síncrona cae, escrituras al primario pueden bloquearse hasta que se restaure la réplica o el operador cambie la política.
- **RPO=0 se refiere a commits que fueron confirmados mientras `sync_state='sync'` y `remote_apply` estaba activo.** No cubre caída simultánea, corrupción lógica ni un modo asíncrono degradado.
- **RTO API** no puede inferirse del tiempo que tarda PostgreSQL en promover; medir HTTP GET/POST por separado. El ensayo `--api` automatiza registro de usuario de laboratorio y mide **GET 200 + POST 201** para RTO. Sin ejecutarlo, no se declara RTO logrado.
- Una partición de red sin fencing podría producir split-brain. Este banco no es un controlador de failover automático en producción.
- La sincronía no equivale a que el sistema completo sea HA: se mantiene un único host Docker, único gateway y necesidad de coordinación con los cambios de P1/R2/R4.

## Evidencia y verificación

Script: `reliability-tests/r1_replication_failover.py` con `prepare-primary`, `start-standby`, `enable-sync`, `status`, `failover --lab-only`. JSON verificables en `docs/p4/evidencia/R1/` **solo después de su ejecución**. Regresión S4: `security-tests/s4_sesion.mjs` contra stack P4 activo. No hay evidencia creada por simulación.

<!-- R1_MEDICIONES_INICIO -->
## Resultados medidos R1 — 12/12/2026

Laboratorio aislado `p4r1cristian`, con caída del único primario mediante `docker compose stop -t 0`
y promoción supervisada tras comprobar que estaba detenido.

- Línea base: punto único de falla reproducido; retorno del primario solo tras reinicio manual.
- Replicación: `streaming|sync`, `synchronous_commit=remote_apply`.
- RPO observado: **0 registros de prueba confirmados perdidos**; registro de control y tablero previo conservados.
- RTO SQL: **0.658 s**; RTO de lectura y escritura REST: **0.817 s**, dentro de la meta de 15 s.
- Después de la promoción: lectura del tablero previo y escritura de un tablero nuevo verificadas.
- Regresión de sesiones S4: **10/10 comprobaciones correctas**.

**Alcance:** una ejecución controlada en un solo host Docker; no demostrar detección autónoma,
RTO garantizado en todos los entornos, supervivencia a la caída del host ni seguridad en
particiones sin fencing. El primario antiguo no debe arrancarse sin resincronización.

Evidencia: `docs/p4/evidencia/R1/r1-baseline-20261212T190416Z.json`, `docs/p4/evidencia/R1/r1-synchronous-20261212T191038Z.json`, `docs/p4/evidencia/R1/r1-failover-20261212T191758Z.json`,
`docs/p4/evidencia/R1/r1-s4-regression-20261212T191558Z.json`.
<!-- R1_MEDICIONES_FIN -->
