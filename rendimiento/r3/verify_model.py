"""Verifica los bindings y límites efectivos antes de desplegar un fixture."""
import subprocess
import sys

import yaml

from run import BENCH_LABEL, LIMITS, require


def verify(services):
    for name, values in LIMITS.items():
        item = services[name]
        require(item["labels"].get(BENCH_LABEL) == "v1"
                and all(str(item["environment"].get(key)) == value for key, value in values.items()),
                f"overlay experimental incompleto en {name}")
    ports = services["reverse-proxy"]["ports"]
    require(len(ports) == 2 and {p["target"] for p in ports} == {80, 443}
            and all(p.get("host_ip") == "127.0.0.1" for p in ports),
            "puertos públicos inesperados. Verificar !override y Compose >= 2.24.4")


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "--":
        raise SystemExit("uso: python3 rendimiento/r3/verify_model.py -- docker compose [opciones]")
    result = subprocess.run([*sys.argv[2:], "config"], capture_output=True, timeout=35)
    if result.returncode:
        raise SystemExit("Compose no pudo producir el modelo efectivo")
    try:
        verify(yaml.safe_load(result.stdout)["services"])
    except (KeyError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error) if type(error) is RuntimeError else "modelo experimental inválido") from None
    print("PASS: dos bindings loopback y límites experimentales aplicados")
