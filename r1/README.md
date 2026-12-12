# P4 R1 — PostgreSQL Streaming Replication (Cristian)

## Alcance y seguridad

Este experimento aplica **solo a `board-db`**. No altera `user-db`, MongoDB, RabbitMQ ni módulos ajenos. `r1/compose.replication.yml` agrega una réplica y habilita el parámetro `BOARD_DB_R1_ENABLED` en `collaboration-api`.

**IMPORTANTE:** La promoción crea una línea de tiempo nueva. NO reiniciar el primario antiguo después del failover sin sincronizarlo usando `pg_rewind`/reconstruir como réplica. El experimento de caída modifica contenedores y **debe ejecutarse en un stack de laboratorio descartable**, no sobre la BD compartida o datos valiosos. No automatizar promoción en particiones de red sin fencing; existiría riesgo de split-brain.

## Ejecutar automáticamente en laboratorio descartable

Desde el worktree `P4-JDSSC`:

```bash
R1_LAB_CONFIRMO=SI bash r1/campana_completa_lab.sh --confirm-destroyable
```

Esto prepara un proyecto Docker **nuevo** `p4r1cristian`, con puertos 18088/18443, ejecuta baseline (caída del único primario), replicación síncrona, S4 y failover con GET/POST autenticados. Requiere Docker utilizable sin sudo y Node. Genera evidencia, **no simula resultados**. No lo repitas sobre un laboratorio ya promovido.

## Aplicación local

Primero crear `P4-JDSSC` desde `origin/P4-JDSS` (rama acumulada del equipo). Aplicar el ZIP usando `python3 instalar_P4_JDSSC.py /ruta/CollaBoard-P4-JDSSC`. El instalador añade archivos nuevos y ajusta solo `colaboracion-module/app/database.py` para activar selección de primario (psycopg multi-host, `target_session_attrs=read-write`, `pool_pre_ping=True`) mediante `BOARD_DB_R1_ENABLED=true`. Preserva los pools ya ajustados por P1 y no sobrescribe otras configuraciones de tus compañeros.

Componer desde la raíz:

```bash
# Antes: crear el archivo local .env en el worktree (ver INSTRUCCIONES-ENTREGA.md).
# Usar un Compose project separado evita tocar los volúmenes del equipo.
export COMPOSE_PROJECT_NAME=p4r1cristian
export COMPOSE_FILE=docker-compose.yml:notifications-module/compose.gateway.yml:r1/compose.replication.yml
# Baseline ANTES: docker compose up -d board-db; luego:
python3 reliability-tests/r1_replication_failover.py baseline --lab-only
# Paso 1: habilitar las conexiones de replicación en el primario (con el primario levantado)
python3 reliability-tests/r1_replication_failover.py prepare-primary
# Paso 2: crear la réplica y comenzar WAL Streaming
python3 reliability-tests/r1_replication_failover.py start-standby
# Paso 3: comprobar réplica y habilitar confirmación sincrónica para RPO=0
python3 reliability-tests/r1_replication_failover.py enable-sync
# Paso 4: comprobar estado sin causar fallos
python3 reliability-tests/r1_replication_failover.py status
```

El script **exige** `COMPOSE_PROJECT_NAME=p4r1cristian` (u otro nombre que empiece por `p4r1`) para proteger los volúmenes del equipo. Use siempre el mismo nombre de proyecto en todos los comandos. El script usa `docker compose` y `.env` mediante Compose. El acceso de replicación se restringe dinámicamente al CIDR real de `net-board`. `enable-sync` se niega a activar sincronía antes de observar `streaming` y `board_standby`.

## Experimento de caída (DESTRUCTIVO)

```bash
# Solo en entorno descartable: detiene board-db, promociona la réplica y NO reinicia el primario.
python3 reliability-tests/r1_replication_failover.py failover --lab-only
# Para probar REST con JWT válido (opcional):
R1_BASE_URL='https://localhost:18443' \
  python3 reliability-tests/r1_replication_failover.py failover --lab-only --api
```

Evidencia JSON de cada ejecución en `docs/p4/evidencia/R1/` (no guardar JWT). La prueba crea una tabla auxiliar `_r1_probe`, inserta un identificador confirmado ANTES de detener el primario, verifica el identificador DESPUÉS de promover y comprueba escritura nueva. Mide RTO de conexión SQL. **Solo con `--api` se mide el RTO REST (se registra automáticamente un usuario descartable, o se usa `R1_JWT` de laboratorio si se suministra)**: `POST /api/boards` (201) y `GET /api/boards/{id}` (200) antes y después del corte. Para verificar la CA local sin desactivar TLS, el script confía automáticamente en `gateway/certs/ca.crt` si existe; nunca usa HTTPS sin verificar. No se afirma que REST haya pasado si no se ejecutó. La acción de promoción se hace después de detener el primario, a propósito, como fencing verificable.

## Qué no está demostrado todavía

- `RPO=0` requiere sincrónica activa (`sync_state='sync'` y `synchronous_commit='remote_apply'`). Streaming asíncrono solamente no basta.
- `RTO<=15s` es objetivo que se debe comprobar con evidencia; no está garantizado por configuración.
- El failover es **promoción supervisada en prueba**, no un orquestador HA completamente automático. Automatizarlo con particiones de red exige quorum/fencing (p. ej. Patroni + DCS), fuera del alcance de este banco.
- La prueba S4 requiere stack levantado; ejecuta `python3 reliability-tests/r1_replication_failover.py s4` y guarda resultado y salida en `docs/p4/evidencia/R1/` (si la CA de desarrollo requiere configuración, usar su procedimiento confiable; no desactivar TLS en producción).

## Archivos

- `docs/adr/0025-replication-hot-warm-spare-postgres.md`: ADR con limitaciones.
- `docs/p4/fragmentos/R1-replication.md`: escenario de seis partes y evidencia pendiente.
- `docs/p4/diagramas/*R1*.drawio`: cuatro vistas y secuencia editables.
- `reliability-tests/r1_replication_failover.py`: preflight, sincronía y experimento medible.
