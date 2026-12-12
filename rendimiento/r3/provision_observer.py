#!/usr/bin/env python3
"""Aprovisiona las cuentas de lectura en el fixture antes de medir."""
import argparse
import json
import os
from pathlib import Path
import secrets
from urllib.parse import quote

from run import HELPERS, LABEL, SVC_LABEL, SERVICES, require


def provision(args):
    require(not args.out.exists(), "usar un archivo de credenciales nuevo")
    docker = HELPERS["Docker"](args.context)
    settings = HELPERS["read_env"](args.env_file)
    project = "p4r3cluster" if args.condition == "B" else "p4r3control"
    if args.condition == "B":
        sandbox = HELPERS["Sandbox"](docker, settings)
        nodes = sandbox.verify()
        seed = next(name for name, state in sandbox.roles().items() if state == "PRIMARY")
        node = nodes[seed]
    else:
        seed = SERVICES[0]
        ids = docker.call("ps", "-q", "--filter", f"label={LABEL}={project}",
                          "--filter", f"label={SVC_LABEL}={seed}").stdout.split()
        require(len(ids) == 1, "se requiere un único MongoDB de control")
        node = docker.inspect(ids[0].decode())[0]
        expected = "p4r3control_a0_mongo" if args.condition == "A0" else "p4r3control_mongo_r3_control_data"
        require(any(m.get("Name") == expected and m["Destination"] == "/data/db" for m in node["Mounts"]),
                "volumen de control inesperado")
    labels = node["Config"]["Labels"]
    require(labels.get(LABEL) == project and labels.get(SVC_LABEL) == seed, "etiquetas del fixture inválidas")
    user, password = (quote(settings[key], safe="") for key in ("MONGO_ROOT_USER", "MONGO_ROOT_PASSWORD"))
    uri = f"mongodb://{user}:{password}@127.0.0.1:27017/admin?authSource=admin&directConnection=true"
    accounts = {}
    for name, database, role in (("STATUS", "admin", "clusterMonitor"),
                                 ("PIXELS", "collaboard_pixels", "read"), ("CHAT", "chat", "read")):
        accounts[name] = {"db": database, "role": role, "user": "r3obs_" + secrets.token_hex(5),
                          "pwd": secrets.token_hex(24)}
    os.umask(0o077)
    with args.out.open("x", encoding="utf-8") as output:
        for name, account in accounts.items():
            print(f"R3_OBSERVER_{name}_USER={account['user']}", file=output)
            print(f"R3_OBSERVER_{name}_PASSWORD={account['pwd']}", file=output)
    script = f"""
try {{
  const client = new Mongo({json.dumps(uri)});
  for (const entry of Object.values({json.dumps(accounts)})) {{
    client.getDB(entry.db).createUser({{user: entry.user, pwd: entry.pwd, roles: [entry.role]}},
                                    {{w: "majority", j: true}});
  }}
  print("PASS observer");
}} catch (_) {{ quit(1); }}
"""
    response = docker.call("exec", "-i", node["Id"], "mongosh", "--quiet", "--norc", "--nodb",
                           "--file", "/dev/stdin", stdin=script, timeout=30)
    require(b"PASS observer" in response.stdout, "no se verificó el aprovisionamiento")
    print("PASS: cuentas read y clusterMonitor aprovisionadas en el fixture")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--condition", choices=("A0", "A", "B"), required=True)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--context")
    try:
        provision(parser.parse_args())
    except (OSError, KeyError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error) if type(error) is RuntimeError else type(error).__name__) from None
