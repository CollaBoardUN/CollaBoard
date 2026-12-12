#!/usr/bin/env bash
set -euo pipefail
umask 077

fail() {
    printf 'R3 volúmenes: %s\n' "$1" >&2
    exit 1
}

nodes=(pixels-nosqldb mongo-node-2 mongo-node-3)
case "${R3_TOPOLOGY:-pss}" in
    pss) ;;
    single) nodes=(pixels-nosqldb) ;;
    *) fail 'topología MongoDB desconocida' ;;
esac
key=/keyfile/keyfile
generation=/state/generation

exec 9>/keyfile/.lock
flock -w 15 9 || fail 'otro proceso está preparando los volúmenes'

if [[ ! -e "$generation" ]]; then
    [[ ! -e "$key" && ! -e /state/replica-set-id ]] ||
        fail 'falta la identidad de un conjunto existente'
    for node in "${nodes[@]}"; do
        entry=$(find "/volumes/$node" -mindepth 1 -maxdepth 1 -print -quit) ||
            fail "no se pudo inspeccionar el volumen de $node"
        [[ -z "$entry" ]] ||
            fail "$node contiene datos sin identidad R3 (standalone o volumen incompatible)"
    done

    # OpenSSL usa el generador criptográfico del sistema operativo Linux.
    openssl rand -base64 756 | tr -d '\n' > /keyfile/.keyfile.new
    chown "$(id -u mongodb):$(id -g mongodb)" /keyfile/.keyfile.new
    chmod 0400 /keyfile/.keyfile.new
    mv /keyfile/.keyfile.new "$key"
    openssl rand -hex 16 > /state/key-generation
    sha256sum "$key" > /state/key.sha256
    for node in "${nodes[@]}"; do
        printf '%s %s\n' "$(cat /state/key-generation)" "$node" > "/volumes/$node/.r3-member"
    done
    mv /state/key-generation "$generation"
    echo 'R3 volúmenes: generación inicial preparada'
fi

[[ -f "$key" && ! -L "$key" ]] || fail 'falta el keyfile persistente'
[[ "$(stat -c '%u:%g:%a:%s' "$key")" == "$(id -u mongodb):$(id -g mongodb):400:1008" ]] ||
    fail 'propietario, modo o tamaño del keyfile incompatible'
sha256sum --check --status /state/key.sha256 || fail 'el keyfile difiere del original'

for node in "${nodes[@]}"; do
    data="/volumes/$node"
    [[ -f "$data/.r3-member" && "$(cat "$data/.r3-member")" == "$(cat "$generation") $node" ]] ||
        fail "$node no pertenece a esta generación o está asignado al miembro equivocado"
    if [[ -f /state/replica-set-id ]]; then
        [[ -f "$data/WiredTiger" && -f "$data/storage.bson" ]] ||
            fail "$node perdió los datos de un conjunto registrado"
    fi
done
printf 'R3 keyfile: verificado con uid:gid=%s:%s y modo 0400\n' "$(id -u mongodb)" "$(id -g mongodb)"
