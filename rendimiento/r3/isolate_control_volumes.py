"""Genera nombres distintos para los volúmenes auxiliares de A0 y A."""
import argparse
from pathlib import Path
import subprocess

import yaml


MONGO_DATA = {"a0_mongo", "mongo_r3_control_data", "mongo_r3_control_keyfile", "mongo_r3_control_state"}


def isolated(volumes, condition):
    return {"volumes": {name: {"name": f"p4r3control_{condition.lower()}_{name}"}
                        for name in volumes if name not in MONGO_DATA}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--condition", choices=("A0", "A"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("compose", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.compose or args.compose[0] != "--":
        parser.error("pasar el comando Compose después de --")
    process = subprocess.run([*args.compose[1:], "config"], capture_output=True, timeout=35)
    if process.returncode:
        raise SystemExit("Compose no pudo producir el modelo base")
    definition = yaml.safe_load(process.stdout)
    volumes = definition.get("volumes", {})
    if any(config.get("external") for config in volumes.values() if config):
        raise SystemExit("revisar manualmente volúmenes externos antes de fijar el control")
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        yaml.safe_dump(isolated(volumes, args.condition), file, sort_keys=True)
