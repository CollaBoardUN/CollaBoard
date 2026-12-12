#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/../.."
root="$PWD"
base_commit=c1557b80b43a3092bb347a975adeed18074e8212
export PATH="$HOME/.local/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
if [[ "${1-}" == --models-only && $# == 2 ]]; then
  compose=("$2")
elif [[ "${1-}" == --config-only && $# == 1 ]]; then
  compose=(docker compose)
elif (( $# == 0 )); then
  compose=(docker compose)
  docker version
  docker buildx version
  docker info --format 'CPUs={{.NCPU}} RAM={{.MemTotal}} Driver={{.Driver}} Cgroup={{.CgroupVersion}}'
  timeout 150s docker run --rm hello-world
else
  printf 'Uso: %s [--config-only | --models-only /ruta/al/compose]\n' "$0" >&2
  exit 2
fi

git --version
python3 --version
python3 -c 'import yaml; print("PyYAML", yaml.__version__)'
node --version
k6 version
free -h
nproc
df -h .
version=$("${compose[@]}" version --short)
dpkg --compare-versions "${version#v}" ge 2.24.4
"${compose[@]}" version
python3 -m unittest discover -s rendimiento/r3 -p test_run.py -v

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git archive "$base_commit" docker-compose.yml notifications-module/compose.gateway.yml | tar -x -C "$work"
base_model=("${compose[@]}" --env-file "$root/.env.example" --profile pixels-ui
  -f "$root/docker-compose.yml" -f "$root/notifications-module/compose.gateway.yml")
control_a0=("${compose[@]}" --env-file "$root/.env.example" --profile pixels-ui
  -f "$work/docker-compose.yml" -f "$work/notifications-module/compose.gateway.yml"
  -f "$root/rendimiento/r3/compose.a0.yml")
labels=(PSS A A0)
for label in "${labels[@]}"; do
  case "$label" in
    PSS) model=("${base_model[@]}" -p p4r3cluster -f "$root/docker-compose.r3.yml") ;;
    A) model=("${base_model[@]}" -p p4r3control -f "$root/docker-compose.r3-control.yml") ;;
    A0) model=("${control_a0[@]}" -p p4r3control) ;;
  esac
  "${model[@]}" config --quiet
  printf '%s\n' "PASS modelo $label sin benchmark"
  if [[ "$label" != PSS ]]; then
    python3 rendimiento/r3/isolate_control_volumes.py --condition "$label" \
      --output "$work/volumes-$label.yml" -- "${model[@]}"
    model+=(-f "$work/volumes-$label.yml")
  fi
  python3 rendimiento/r3/verify_model.py -- "${model[@]}" -f "$root/docker-compose.r3-benchmark.yml"
  printf '%s\n' "PASS modelo $label con benchmark"
done
