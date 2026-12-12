#!/usr/bin/env python3
"""Revisa el Compose integrado o arranca solo el modelo efectivo de MongoDB."""

import argparse
import json
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import yaml


NODES = ("pixels-nosqldb", "mongo-node-2", "mongo-node-3")
JOBS = ("mongo-keyfile-init", "mongo-rs-init")
R3 = {"pixels-nosqldb", "chat-api", "pixels-api"}
BASE_FILES = ("docker-compose.yml", "notifications-module/compose.gateway.yml")
RS_FILE = "docker-compose.r3.yml"
CONTROL_FILE = "docker-compose.r3-control.yml"


def require(condition, label):
    if not condition:
        raise ValueError(label)


def config(compose, files):
    arguments = [argument for path in files for argument in ("-f", path)]
    result = subprocess.run(compose + arguments + ["--profile", "pixels-ui", "config"], capture_output=True)
    require(result.returncode == 0, "config falló; consulte config --quiet")
    return yaml.safe_load(result.stdout)


def verify(base, effective, control=False):
    original = base["services"]
    services = effective["services"]
    nodes = NODES[:1] if control else NODES
    require(len(original) == 17 and set(services) == set(original) | set(nodes[1:] + JOBS),
            "membresía del modelo Compose incorrecta")
    for name, service in original.items():
        if name not in R3:
            require(service == services[name], f"servicio ajeno a R3 alterado: {name}")
    require(base["networks"] == effective["networks"] and effective["networks"]["net-mongo"]["internal"],
            "las redes base cambiaron")
    require(all(effective["volumes"].get(name) == data for name, data in base["volumes"].items()
                if not control or name != "pixels_mongo_data"),
            "los volúmenes base cambiaron")

    data_volumes = set()
    key_volumes = set()
    for name in nodes:
        node = services[name]
        test = node["healthcheck"]["test"]
        require(node["image"] == services[JOBS[0]]["image"] == services[JOBS[1]]["image"] and
                set(node["networks"]) == {"net-mongo"} and
                all(not node.get(key) for key in ("ports", "privileged", "container_name")),
                f"red, imagen o exposición incorrecta: {name}")
        require(node["command"][:8] == [
            "mongod", "--replSet", "rs0", "--bind_ip_all", "--keyFile",
            "/etc/mongo-keyfile/keyfile", "--setParameter", "enableLocalhostAuthBypass=false",
        ], f"arranque inválido: {name}")
        if name == NODES[0]:
            require(len(test) == 2 and test[0] == "CMD-SHELL" and
                    "exec bash /opt/r3/rs-init.sh health" in test[1], "healthcheck de la semilla alterado")
        else:
            require(test == ["CMD", "bash", "/opt/r3/rs-init.sh", "health"], f"healthcheck inválido: {name}")
        require(node["depends_on"]["mongo-keyfile-init"]["condition"] == "service_completed_successfully",
                f"{name} no espera el keyfile")
        mounts = {mount["target"]: mount for mount in node["volumes"]}
        key = mounts.get("/etc/mongo-keyfile", {})
        require(key.get("type") == "volume" and key.get("read_only"), f"keyfile inseguro: {name}")
        require(mounts["/opt/r3/rs-init.sh"]["read_only"], f"sonda de salud modificable: {name}")
        key_volumes.add(key["source"])
        data_volumes.add(mounts["/data/db"]["source"])
        if name == NODES[0]:
            require(mounts["/docker-entrypoint-initdb.d"]["type"] == "tmpfs",
                    "el script standalone heredado sigue montado")
        else:
            require(not node.get("environment"), f"credenciales de inicialización en {name}")
    expected_key = "mongo_r3_control_keyfile" if control else "mongo_r3_keyfile"
    require(len(data_volumes) == len(nodes) and key_volumes == {expected_key}, "volúmenes de MongoDB incorrectos")
    require(services[JOBS[0]]["network_mode"] == "none" and set(services[JOBS[1]]["networks"]) == {"net-mongo"},
            "red incorrecta en los inicializadores")
    bootstrap_deps = services[JOBS[1]]["depends_on"]
    require(set(bootstrap_deps) == set(nodes) and
            all(value["condition"] == "service_healthy" for value in bootstrap_deps.values()),
            "el bootstrap debe esperar la salud de los miembros configurados")
    if control:
        require(all(services[job]["environment"].get("R3_TOPOLOGY") == "single" for job in JOBS),
                "control A debe inicializar exactamente un votante")
        require(data_volumes == {"mongo_r3_control_data"}, "control A carece de volumen propio")

    users = set()
    passwords = set()
    for service, database, variable in (
        ("chat-api", "chat", "MONGODB_URI"),
        ("pixels-api", "collaboard_pixels", "PIXELS_MONGO_URI"),
    ):
        api = services[service]
        old = original[service]
        allowed = {"environment", "depends_on"}
        if service == "pixels-api":
            allowed.add("build")
            build = api["build"]
            require(build["dockerfile"] == "pixel-backend/Dockerfile.r3" and
                    build["context"].replace("\\", "/").rstrip("/").endswith("/pixels-module"),
                    "la imagen R3 debe compilar con el lockfile del workspace Pixels")
        require(all(api[key] == old[key] for key in old if key not in allowed),
                f"configuración ajena a R3 alterada en {service}")
        require(all(api["depends_on"][key] == value for key, value in old["depends_on"].items()) and
                api["depends_on"][JOBS[1]]["condition"] == "service_completed_successfully",
                f"dependencias incorrectas en {service}")
        env = api["environment"]
        uri = urlsplit(env[variable])
        require(uri.scheme == "mongodb" and uri.netloc.rsplit("@", 1)[-1] == ",".join(host + ":27017" for host in nodes)
                and uri.path == "/" + database and parse_qs(uri.query) == {
                    "authSource": [database], "replicaSet": ["rs0"], "retryWrites": ["true"],
                    "w": ["majority"], "journal": ["true"],
                } and uri.username and uri.password, f"URI R3 inválida en {service}")
        require(all(env.get(key) == value for key, value in old["environment"].items()
                    if key not in {variable, "MONGODB_URL"}), f"entorno original alterado en {service}")
        require(service != "pixels-api" or env.get("MONGODB_URL") == env[variable], "precedencia Pixels incorrecta")
        users.add(uri.username)
        passwords.add(uri.password)
    root = services[JOBS[1]]["environment"]
    require(len(users | {root["MONGO_ROOT_USER"]}) == 3 and len(passwords | {root["MONGO_ROOT_PASSWORD"]}) == 3,
            "las credenciales de aplicación y administración deben ser distintas")
    print(f"PASS Compose · 17 servicios originales, {len(nodes) + 1} de R3, redes y servicios ajenos preservados")
    print(f"PASS MongoDB · rs0, {len(nodes)} volúmenes de datos, keyfile de solo lectura, sin puertos, bootstrap ordenado")
    print(f"PASS URIs · {len(nodes)} hosts, rs0, majority+journal, retryWrites y autenticación separada")


def verify_control_parity(pss, control):
    a, b = control["services"], pss["services"]
    for node in NODES:
        for key in ("image", "command", "cpus", "mem_limit"):
            require(a[NODES[0]][key] == b[node][key], f"control A difiere en {key} de {node}")
    for service in ("chat-api", "pixels-api"):
        left = {**a[service], "environment": dict(a[service]["environment"])}
        for key in ("MONGODB_URI", "MONGODB_URL", "PIXELS_MONGO_URI"):
            if key in left["environment"]:
                left["environment"][key] = left["environment"][key].replace(
                    "@pixels-nosqldb:27017/", "@pixels-nosqldb:27017,mongo-node-2:27017,mongo-node-3:27017/")
        require(left == b[service], f"control A difiere del cliente {service}")
    print("PASS paridad A/B · imagen MongoDB, opciones WiredTiger/oplog, CPU/RAM por nodo y clientes")


def smoke(compose, effective, command):
    # Compose 2.2.3 crea las redes del modelo completo aun al seleccionar
    # un servicio. Limitar el modelo evita consumir seis subredes ajenas a R3.
    services = {name: effective["services"][name] for name in NODES + JOBS if name in effective["services"]}
    volume_names = {mount["source"] for service in services.values()
                    for mount in service.get("volumes", []) if mount["type"] == "volume"}
    model = {
        "services": services,
        "networks": {"net-mongo": effective["networks"]["net-mongo"]},
        "volumes": {name: effective["volumes"][name] for name in volume_names},
    }
    # Preserve literal dollar signs when Compose interpolates the model again.
    content = json.dumps(model, ensure_ascii=True).replace("$", "$$")
    return subprocess.run(compose + ["-f", "-", *command], input=content, text=True, timeout=200).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context")
    parser.add_argument("--project", default="p4r3cluster")
    parser.add_argument("--env-file", default=".env.example")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--smoke-up", action="store_true")
    actions.add_argument("--smoke-check", action="store_true")
    actions.add_argument("--control-smoke", action="store_true")
    parser.add_argument("--control", action="store_true", help="verifica paridad de A con el modelo PSS")
    args = parser.parse_args()
    if (args.smoke_up or args.smoke_check) and (args.project != "p4r3cluster" or args.env_file == ".env.example"):
        parser.error("el smoke exige p4r3cluster y un archivo de entorno de prueba independiente")
    if args.control_smoke and (args.project != "p4r3control" or args.env_file == ".env.example"):
        parser.error("el control A exige p4r3control y un archivo de entorno de prueba independiente")
    compose = ["docker"]
    if args.context:
        compose += ["--context", args.context]
    compose += ["compose", "-p", args.project, "--env-file", args.env_file]
    try:
        base = config(compose, BASE_FILES)
        effective = config(compose, (*BASE_FILES, RS_FILE))
        verify(base, effective)
        if args.control or args.control_smoke:
            control = config(compose, (*BASE_FILES, CONTROL_FILE))
            verify(base, control, control=True)
            verify_control_parity(effective, control)
            if args.control_smoke:
                return smoke(compose, control, ["up", "-d", "mongo-rs-init"])
        if args.smoke_up:
            return smoke(compose, effective, ["up", "-d", "mongo-rs-init"])
        if args.smoke_check:
            return smoke(compose, effective, ["run", "--rm", "--no-deps", "-T", "mongo-rs-init", "smoke"])
        return 0
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired, yaml.YAMLError) as error:
        print(f"FAIL Compose R3: {error}" if type(error) is ValueError else
              f"FAIL Compose R3: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
