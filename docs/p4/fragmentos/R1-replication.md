# P4 · R1 — Replication Pattern: PostgreSQL Hot/Warm Spare

**Responsable:** Cristian Camilo García Palacios. **Rama de entrega:** `P4-JDSSC`.

## Escenario de seis partes

| Parte | Descripción |
|---|---|
| Fuente | Fallo del proceso o contenedor primario `board-db` del dominio de colaboración (no caída física del host Docker). |
| Estímulo | Primario se detiene abruptamente después de confirmar cambios en tableros. |
| Artefacto | PostgreSQL 16: primario `board-db`, standby `board-db-replica`, WAL y conexión SQLAlchemy desde `collaboration-api`. |
| Entorno | Stack P4 en laboratorio aislado, replica `sync`, `remote_apply` y acceso restringido a `net-board`. |
| Respuesta | Promoción supervisada de standby mediante `pg_promote()` tras verificar detención real del primario; reconexión del pool a nodo `read-write` sin reiniciar la API. |
| Medida | RPO=0 para transacciones confirmadas durante sincronía y RTO de lectura 200 + escritura 201 <=15 s; ver resultados medidos de este laboratorio en la sección de pruebas. |

## Problema previo P3

Existe una sola base de tableros en `docker-compose.yml`: caída de `board-db` deja al módulo sin persistencia disponible. En P3 no había standby, WAL streaming ni mecanismo de promoción. Esta limitación estructural se reproduce en un proyecto aislado mediante `baseline --lab-only`: una vez detenido el único `board-db`, se observa indisponibilidad SQL y la recuperación exige reiniciarlo. Su duración se conserva como evidencia de baseline, **sin confundirla con RTO de R1**.

## Implementación R1

`r1/compose.replication.yml` agrega la réplica y configura WAL. `r1/standby-entrypoint.sh` realiza `pg_basebackup` una sola vez en volumen nuevo. `prepare-primary` autoriza replicación desde el CIDR de `net-board`. `enable-sync` activa `synchronous_standby_names` y `remote_apply` solo cuando el standby está conectado y listo. `collaboration-api` usa selección de primario mediante `target_session_attrs=read-write` y `pool_pre_ping` cuando está activo el overlay.

Se eligió **promoción supervisada con fencing demostrable**, no un agente de failover automático que pueda promocionar una réplica mientras el primario continúa vivo en una partición de red. Es una limitación explícita frente al objetivo de conmutación desatendida del plan original.

## Prueba automática y medidas

1. Estado antes: `pg_stat_replication` con `application_name=board_standby`, `state=streaming`, `sync_state=sync`; `SHOW synchronous_commit` = `remote_apply`.
2. Comprobar transacción confirmada guardando ID de prueba en tabla auxiliar `_r1_probe`.
3. Detener el primario en un entorno descartable y verificar que no está corriendo.
4. Promover standby con `pg_promote()`; comprobar conservación del registro, escritura nueva y tiempo de SQL desde el fallo.
5. Con `--api` y usuario de laboratorio creado automáticamente (o `R1_JWT` opcional), comprobar antes y después `GET /api/boards/{id}` (200), `POST /api/boards` (201) y medir el RTO del par lectura/escritura.
6. Registrar salida JSON y re-ejecutar S4 con `python3 reliability-tests/r1_replication_failover.py s4` para generar evidencia P4 propia.

**Resultados actuales (12/12/2026, laboratorio descartable `p4r1cristian`):** baseline SPOF reproducido; standby `streaming|sync` con `remote_apply`; RPO observado **0 registros de prueba confirmados perdidos**; RTO SQL **0.658 s**; RTO REST GET/POST **0.817 s** (objetivo <= 15 s: **OK**); lectura previa preservada y escritura posterior exitosa; regresión S4 **10/10 OK**. Promoción supervisada después de detener y comprobar el primario: no implica recuperación automática ante cualquier fallo ni tolerancia a la pérdida del host.

## Vistas y secuencia

Se proporcionan diagramas draw.io independientes para C&C, despliegue, capas, descomposición y secuencia R1. Identificar en morado `#7C3AED`: primaria, réplica, WAL, promoción y reconexión. En despliegue la réplica se encuentra únicamente en `net-board`; no posee puerto público.

## Riesgos

- Pérdida de disponibilidad de escrituras cuando falla el standby sincrónico.
- Primario antiguo necesita `pg_rewind`/recreación antes de regresar.
- `RTO<=15s` no garantizado; medir REST explícitamente.
- Dos contenedores en un mismo host no toleran la pérdida física del host.
- El instalador inserta el selector de primario conservando los parámetros de los pools P1. El resultado solo se considerará integrado cuando se publiquen los cambios y pasen las pruebas del equipo.

## Defensa resumida

*Problema:* un solo PostgreSQL implica punto único de fallo. *Patrón:* Hot/Warm Spare con replicación WAL sincrónica. *Evidencia:* commit confirmado preservado en standby y retorno medido de escritura y lectura tras promoción. *Compromiso:* RPO=0 sacrifica disponibilidad ante caída del standby, y no hay failover automático seguro sin fencing.

**Referencias:** ADR 0025, `reliability-tests/r1_replication_failover.py`, PostgreSQL 16: Warm Standby / Streaming Replication, SQLAlchemy 2: Pooling.
