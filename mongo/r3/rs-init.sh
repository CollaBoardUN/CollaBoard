#!/usr/bin/env bash
set -euo pipefail
umask 077
export R3_ACTION="${1:-bootstrap}"

case "$R3_ACTION" in
    health)
        # Require a replica-mode process, including an uninitialized member.
        exec timeout 5s mongosh --norc --quiet \
            'mongodb://127.0.0.1:27017/admin?directConnection=true&serverSelectionTimeoutMS=2000' \
            --eval 'const hello = db.hello(); quit((hello.isreplicaset || hello.setName === "rs0") && db.runCommand({ping:1}).ok === 1 ? 0 : 1)'
        ;;
    bootstrap)
        # Serialize repeated/concurrent bootstrap runs for this project.
        exec 9>/state/.bootstrap.lock
        flock -w 15 9 || { echo 'R3: otro bootstrap está en curso' >&2; exit 1; }
        ;;
    smoke|chat|pixels) ;;
    *) echo 'Uso: rs-init.sh [health|bootstrap|smoke|chat|pixels]' >&2; exit 2 ;;
esac

if timeout -k 5s 190s mongosh --norc --quiet --nodb --file /opt/r3/rs-init.js; then
    exit 0
else
    code=$?
    case "$code" in
        124|137) echo 'R3: venció el tiempo de ejecución de mongosh' >&2 ;;
    esac
    exit "$code"
fi
