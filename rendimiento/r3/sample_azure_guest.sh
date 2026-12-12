#!/usr/bin/env bash
# Muestreo fuera de Azure Monitor, con hora UTC y duración acotada.
set -euo pipefail
umask 077
export TZ=UTC LC_ALL=C S_TIME_FORMAT=ISO
if [[ $# -ne 2 || ! "$2" =~ ^[1-9][0-9]{0,2}$ || "$2" -gt 900 ]]; then
  printf 'Uso: %s directorio-nuevo segundos (1–900)\n' "$0" >&2
  exit 2
fi
mkdir -- "$1"
date -u +%FT%T.%NZ > "$1/start-utc.txt"
mpstat -P ALL 1 "$2" > "$1/cpu.txt" &
cpu=$!
iostat -xz -t -y 1 "$2" > "$1/disk.txt" &
disk=$!
sar -n DEV 1 "$2" > "$1/network.txt" &
network=$!
vmstat -w -t -y 1 "$2" > "$1/pressure.txt" &
pressure=$!
cleanup() {
  for pid in "$cpu" "$disk" "$network" "$pressure"; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  wait "$cpu" "$disk" "$network" "$pressure" 2>/dev/null || true
}
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM
status=0
for pid in "$cpu" "$disk" "$network" "$pressure"; do
  wait "$pid" || status=1
done
date -u +%FT%T.%NZ > "$1/end-utc.txt"
exit "$status"
