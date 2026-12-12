#!/bin/sh
# Replica PostgreSQL 16; no altera ni elimina datos del primario.
set -eu
: "${POSTGRES_USER:?}" "${POSTGRES_PASSWORD:?}" "${PGDATA:?}"
mkdir -p "$PGDATA" /var/lib/postgresql
chown -R postgres:postgres /var/lib/postgresql/data
# La contraseña no aparece en el comando ni en los logs.
printf 'board-db:5432:*:%s:%s\n' "$POSTGRES_USER" "$POSTGRES_PASSWORD" > /var/lib/postgresql/.pgpass
chown postgres:postgres /var/lib/postgresql/.pgpass
chmod 0600 /var/lib/postgresql/.pgpass
# su-exec changes UID but not necessarily HOME. Force the credential lookup path.
export PGPASSFILE=/var/lib/postgresql/.pgpass
if [ ! -f "$PGDATA/PG_VERSION" ]; then
  echo 'R1: clonando primario mediante pg_basebackup (el bootstrap debe haber habilitado acceso de replicación)'
  # Clonar solo en volumen vacío; NO re-clonar ni borrar una instancia promovida.
  su-exec postgres pg_basebackup \
    -d "host=board-db port=5432 user=$POSTGRES_USER application_name=board_standby connect_timeout=2" \
    -D "$PGDATA" -Fp -Xs -R --no-password
fi
chown -R postgres:postgres "$PGDATA"
chmod 0700 "$PGDATA"
exec su-exec postgres postgres -D "$PGDATA" -c hot_standby=on
