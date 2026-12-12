#!/usr/bin/env python3
"""Complemento de S3 para el proyecto Compose R3, con Docker y Python 3."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys


NODES = ("pixels-nosqldb", "mongo-node-2", "mongo-node-3")
APPS = {"chat-api": ("MONGODB_URI", "chat"), "pixels-api": ("PIXELS_MONGO_URI", "pixels")}
# Misma imagen fijada que los nodos (docker-compose.r3.yml); el sondeo usa --pull=never.
PROBE_IMAGE = os.environ.get("R3_MONGO_IMAGE", "mongo:7.0.43")
PROBE_TMPFS = ("--tmpfs", "/data/db", "--tmpfs", "/data/configdb")
KEYFILE_TARGET = "/etc/mongo-keyfile"


def require(condition, description):
    if not condition:
        raise ValueError(description)


class Docker:
    def __init__(self, context):
        self.prefix = ["docker", "--context", context] if context else ["docker"]

    def call(self, *args, env=None, input_data=None):
        result = subprocess.run(
            self.prefix + list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            input=input_data,
            timeout=45,
            check=False,
        )
        # Downgrade error output to the command category to avoid exposing env/URIs.
        require(result.returncode == 0, f"Docker devolvió {result.returncode} en {args[0]}")
        return result.stdout


def inspect_project(docker, project):
    identifiers = docker.call(
        "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"
    ).split()
    require(identifiers, f"proyecto inexistente: {project}")
    by_service = {}
    for container in json.loads(docker.call("inspect", *identifiers)):
        labels = container["Config"]["Labels"]
        if labels.get("com.docker.compose.oneoff", "").lower() == "true":
            continue
        service = labels.get("com.docker.compose.service")
        if not service:
            continue
        require(service not in by_service, f"más de un contenedor para {service}")
        by_service[service] = container
    return by_service


def verify_network(docker, project, containers, mongo_only):
    network = json.loads(docker.call("network", "inspect", f"{project}_net-mongo"))[0]
    require(network["Internal"] and network["Driver"] == "bridge", "net-mongo debe ser interna")
    expected = set(NODES) if mongo_only else set(NODES) | set(APPS)
    require(expected <= containers.keys(), "faltan servicios R3")
    attached = set((network["Containers"] or {}).keys())
    require(attached == {containers[service]["Id"] for service in expected}, "membresía de net-mongo incorrecta")
    for job in ("mongo-keyfile-init", "mongo-rs-init"):
        state = containers.get(job, {}).get("State", {})
        require(state.get("Status") == "exited" and state.get("ExitCode") == 0, f"{job} no finalizó con éxito")
    require(containers["mongo-keyfile-init"]["HostConfig"]["NetworkMode"] == "none",
            "el generador del keyfile tiene red")

    key_sources = set()
    data_sources = set()
    addresses = []
    for service in NODES:
        node = containers[service]
        require(node["State"]["Running"] and not node["HostConfig"]["Privileged"], f"{service} inactivo o privilegiado")
        require(not node["HostConfig"]["PortBindings"] and not any((node["NetworkSettings"]["Ports"] or {}).values()),
                f"{service} publica un puerto")
        networks = node["NetworkSettings"]["Networks"]
        require(set(networks) == {network["Name"]}, f"{service} conectado a otra red")
        addresses.append(str(ipaddress.IPv4Address(networks[network["Name"]]["IPAddress"])))
        mounts = {mount["Destination"]: mount for mount in node["Mounts"]}
        keyfile = mounts[KEYFILE_TARGET]
        require(not keyfile["RW"] and keyfile["Type"] == "volume", f"keyfile no está en volumen de solo lectura: {service}")
        key_sources.add(keyfile["Name"])
        data_sources.add(mounts["/data/db"]["Name"])
        mode = docker.call(
            "exec", node["Id"], "bash", "-ec",
            'test "$(cat /proc/1/comm)" = mongod; '
            'read -r _ uid _ < <(awk \'/^Uid:/\' /proc/1/status); '
            'read -r _ gid _ < <(awk \'/^Gid:/\' /proc/1/status); '
            'test "$(stat -c %u:%g:%a /etc/mongo-keyfile/keyfile)" = "$uid:$gid:400"; '
            'printf "%s:%s:0400\\n" "$uid" "$gid"',
        ).strip()
        print(f"PASS {service} · red interna, sin puertos publicados, keyfile {mode}")
    require(len(key_sources) == 1 and len(data_sources) == 3, "volúmenes MongoDB incorrectos")
    return addresses


def verify_clients(docker, containers, addresses):
    script = (Path(__file__).resolve().parents[1] / "mongo/r3/rs-init.js").read_text(encoding="utf-8")
    for service, container in containers.items():
        if service in NODES or not container["State"]["Running"]:
            continue
        namespace = ("run", "--rm", "--pull=never", "--network", f"container:{container['Id']}", *PROBE_TMPFS)
        operation = "&&" if service in APPS else "||"
        tests = [f"timeout 2s bash -c 'true </dev/tcp/{address}/27017' 2>/dev/null" for address in addresses]
        expression = f" {operation} ".join(tests)
        if service not in APPS:
            expression = f"if {expression}; then exit 1; fi"
        docker.call(*namespace, "--entrypoint", "bash", PROBE_IMAGE, "-ec", expression)
        if service not in APPS:
            print(f"PASS {service} · TCP denegado hacia los tres miembros")
            continue

        env_name, action = APPS[service]
        env = dict(value.split("=", 1) for value in container["Config"]["Env"])
        uri = env.get(env_name)
        require(uri and (action != "pixels" or env.get("MONGODB_URL") == uri), f"URI inconsistente en {service}")
        docker.call(
            *namespace, "-i", "-e", "R3_PROBE_URI", "-e", "R3_ACTION", "--entrypoint", "timeout",
            PROBE_IMAGE, "35s", "mongosh", "--norc", "--quiet", "--nodb", "--file", "/dev/stdin",
            env={**os.environ, "R3_PROBE_URI": uri, "R3_ACTION": action}, input_data=script,
        )
        print(f"PASS {service} · TCP y autenticación desde su red; acceso cruzado y administrativo denegado")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--context")
    parser.add_argument("--mongo-only", action="store_true", help="verifica solo la infraestructura MongoDB")
    options = parser.parse_args()
    docker = Docker(options.context)
    try:
        containers = inspect_project(docker, options.project)
        addresses = verify_network(docker, options.project, containers, options.mongo_only)
        if options.mongo_only:
            print("NOT RUN alcance TCP desde APIs y servicios ajenos (requiere el stack integrado)")
        else:
            require(all(containers[service]["State"]["Running"] for service in APPS), "APIs inactivas")
            verify_clients(docker, containers, addresses)
        return 0
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        print(f"FAIL R3: {error}" if isinstance(error, ValueError) else f"FAIL R3: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
