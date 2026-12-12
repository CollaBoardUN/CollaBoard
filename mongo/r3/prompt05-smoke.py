#!/usr/bin/env python3
"""Smoke destructivo solo para el PRIMARY sintético de p4r3cluster; restaura el nodo en finally."""
import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

PROJECT = "p4r3cluster"
SERVICES = ("pixels-nosqldb", "mongo-node-2", "mongo-node-3")
NETWORK = PROJECT + "_net-mongo"
LABEL = "com.docker.compose.project"
SVC_LABEL = "com.docker.compose.service"
PROMPT_LABEL = "com.collaboard.r3.prompt"
RED = "#EF4444"
BLUE = "#0EA5E9"

def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)

def read_env(path):
    result = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.startswith("#"):
            result[key.strip()] = value.strip().strip("\"'")
    return result

def uri(env, prefix, database):
    account = quote(env[prefix + "_USER"], safe="")
    password = quote(env[prefix + "_PASSWORD"], safe="")
    hosts = ",".join(host + ":27017" for host in SERVICES)
    return (f"mongodb://{account}:{password}@{hosts}/{database}?authSource={database}"
            "&replicaSet=rs0&retryWrites=true&w=majority&journal=true&serverSelectionTimeoutMS=2000")

class Docker:
    def __init__(self, context):
        self.command = ["docker"]
        if context:
            self.command += ["--context", context]

    def call(self, *args, stdin=None, env=None, timeout=25, check=True):
        result = subprocess.run(
            self.command + list(args), input=stdin.encode() if stdin else None,
            capture_output=True, env=env, timeout=timeout, check=False,
        )
        if check:
            require(result.returncode == 0, f"Docker {args[0]} falló ({result.returncode})")
        return result

    def inspect(self, *names):
        return json.loads(self.call("inspect", *names).stdout)

class Sandbox:
    def __init__(self, docker, env):
        self.docker = docker
        self.admin = uri(env, "MONGO_ROOT", "admin")
        self.pixels = uri(env, "PIXELS_MONGO", "collaboard_pixels")
        self.nodes = dict(zip(SERVICES, docker.inspect(*(f"{PROJECT}-{s}-1" for s in SERVICES))))

    def verify(self, all_healthy=True):
        members = self.docker.inspect(*(node["Id"] for node in self.nodes.values()))
        network = json.loads(self.docker.call("network", "inspect", NETWORK).stdout)[0]
        require(network["Internal"] and network["Labels"].get(LABEL) == PROJECT, "red de sandbox incorrecta")
        volumes = set()
        for service, entry in zip(SERVICES, members):
            labels = entry["Config"]["Labels"]
            require(labels.get(LABEL) == PROJECT and labels.get(SVC_LABEL) == service, "identidad Compose incorrecta")
            require(entry["Config"]["Image"] in {"mongo:7", "mongo:7.0.43"} and not entry["HostConfig"]["PortBindings"],
                    "contenedor MongoDB incorrecto")
            mounts = {mount["Destination"]: mount for mount in entry["Mounts"]}
            require(mounts["/data/db"]["Name"].startswith(PROJECT + "_")
                    and mounts["/etc/mongo-keyfile"]["Name"].startswith(PROJECT + "_")
                    and not mounts["/etc/mongo-keyfile"]["RW"], "montajes fuera del sandbox")
            volumes.add(mounts["/data/db"]["Name"])
            if all_healthy:
                require(entry["State"]["Health"]["Status"] == "healthy", "miembro sin healthcheck sano")
        require(len(volumes) == 3, "los volúmenes de datos deben ser independientes")
        return {service: entry for service, entry in zip(SERVICES, members)}

    def mongo(self, body, administrative=False):
        nodes = self.docker.inspect(*(entry["Id"] for entry in self.nodes.values()))
        source = next(entry["Id"] for entry in nodes if entry["State"]["Running"])
        connection = json.dumps(self.admin if administrative else self.pixels)
        database = "admin" if administrative else "collaboard_pixels"
        script = f"""
        try {{
            const db = new Mongo({connection}).getDB({json.dumps(database)});
            const value = (() => {{ {body} }})();
            print(JSON.stringify(value));
        }} catch (error) {{ quit(1); }}
        """
        result = self.docker.call("exec", "-i", source, "timeout", "12s",
                                  "mongosh", "--norc", "--quiet", "--nodb", "--file", "/dev/stdin", stdin=script)
        return json.loads(result.stdout)

    def roles(self):
        status = self.mongo(
            "const s=db.runCommand({replSetGetStatus:1}); return {set:s.set, "
            "nodes:Object.fromEntries(s.members.filter(m=>m.health===1).map(m=>[m.name.split(':')[0],m.stateStr]))};",
            administrative=True,
        )
        require(status["set"] == "rs0", "identidad lógica de rs0 incorrecta")
        return status["nodes"]

    def pick_coordinates(self, count=4):
        used = self.mongo(
            'return db.runCommand({find:"pixels",filter:{x:{$gte:165,$lt:200},y:{$gte:165,$lt:200}},'
            'projection:{_id:0,x:1,y:1},readConcern:{level:"majority"},batchSize:1300})'
            '.cursor.firstBatch.map(v=>[Number(v.x),Number(v.y)]);'
        )
        free = [(x, y) for y in range(165, 200) for x in range(165, 200)
                if [x, y] not in used and (x, y) != (199, 197)]
        require(len(free) >= count, "faltan coordenadas sintéticas libres")
        return free[:count]

    def colors(self, coordinates):
        filters = [{"x": x, "y": y} for x, y in coordinates]
        return self.mongo(
            f'return db.runCommand({{find:"pixels",filter:{{"$or":{json.dumps(filters)}}},'
            'projection:{_id:0,x:1,y:1,color:1},readConcern:{level:"majority"}})'
            '.cursor.firstBatch.map(v=>({x:Number(v.x),y:Number(v.y),color:v.color}));'
        )

def until(description, probe, seconds=32):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            observation = probe()
            if observation:
                return observation
        except (ValueError, RuntimeError, subprocess.TimeoutExpired, StopIteration):
            pass
        time.sleep(0.35)
    raise RuntimeError(description)

def current_primary(roles):
    return next((service for service, role in roles.items() if role == "PRIMARY"), None)

def smoke(docker, sandbox, image, audit=False):
    sandbox.verify()
    before = sandbox.roles()
    primary = current_primary(before)
    require(primary and len(before) == 3 and sorted(before.values()) == ["PRIMARY", "SECONDARY", "SECONDARY"],
            "precondición: rs0 debe tener tres miembros sanos")
    print(f"rs0 verificado antes de modificarlo: {before}", flush=True)
    first, touched, during, shutdown, *extra = sandbox.pick_coordinates(103 if audit else 4)
    seed = [dict(x=x, y=y, color=RED, author="r3-prompt05-fixture") for x,y in (first, touched)]
    require(sandbox.mongo(f"return db.pixels.insertMany({json.dumps(seed)}, {{writeConcern:{{w:'majority',j:true}}}}).acknowledged;"),
            "los datos iniciales de prueba no obtuvieron confirmación")

    app = f"{PROJECT}-pixels-p05-{uuid4().hex[:8]}"
    mongo_uri = sandbox.pixels
    config_env = {**os.environ, "PIXELS_MONGO_URI": mongo_uri, "MONGODB_URL": mongo_uri,
                  "PIXELS_BATCH_INTERVAL_MS": "50", "COOLDOWN_SECONDS": "5.0"}
    docker.call("run", "-d", "--pull=never", "--name", app, "--network", "bridge",
                "--label", PROMPT_LABEL + "=05", "--label", "com.collaboard.r3.project=" + PROJECT,
                "--memory", "256m", "--cpus", "1", "-e", "PIXELS_MONGO_URI",
                "-e", "MONGODB_URL", "-e", "PIXELS_BATCH_INTERVAL_MS", "-e", "COOLDOWN_SECONDS",
                image, env=config_env)
    started = docker.inspect(app)[0]["State"]["StartedAt"]

    def get(path):
        result = docker.call("exec", app, "wget", "-qO-", "http://127.0.0.1:8000" + path, timeout=8)
        return json.loads(result.stdout)

    def place(coord, color, user):
        x,y = coord
        body = json.dumps(dict(x=x, y=y, color=color, user_id=user), separators=(",", ":"))
        return docker.call("exec", app, "wget", "-S", "-O", "-", "--header", "Content-Type: application/json",
                           "--post-data", body, "http://127.0.0.1:8000/api/pixels/place", timeout=8, check=False)

    def confirmed(coord, color):
        return {"x": coord[0], "y": coord[1], "color": color} in sandbox.colors([coord])

    try:
        health = until("Pixels no inició sin acceso a net-mongo", lambda: get("/api/health"))
        require(health["status"] == "healthy" and health["databaseConnected"] is False, "liveness inicial incorrecta")
        accepted = place(touched, BLUE, "p05-offline-" + app)
        require(accepted.returncode == 0 and json.loads(accepted.stdout)["success"], "admisión offline incorrecta")
        reject = place(touched, RED, "p05-offline-" + app)
        require(b"429" in reject.stderr and reject.returncode != 0, "cooldown no se preservó")
        require(confirmed(touched, RED), "un HTTP 200 no debe persistir sin acceso a MongoDB")
        print(f"PASS inicio offline, HTTP 200 de admisión y cooldown HTTP 429; MongoDB conserva {touched} rojo", flush=True)

        if audit:
            metrics = until("la cola offline no retuvo su primer evento",
                            lambda: (m if (m := get("/internal/r3/persistence"))["oldest_pending_age_ms"] >= 21_000 else None))
            require(metrics["pending"] == 1 and metrics["first_attempts"] == 0
                    and metrics["expired_before_first_attempt"] == 0, "venció un evento sin intento")
            require(get("/api/health")["persistence_state"] == "retrying", "liveness offline incorrecta")
            overloaded = place(touched, RED, "p06-pressure-" + app)
            require(overloaded.returncode != 0 and b"503" in overloaded.stderr, "faltó el rechazo por antigüedad")
            require({"x": touched[0], "y": touched[1], "color": BLUE} in get("/api/pixels/board")["pixels"],
                    "un rechazo modificó el canvas")
            require(get("/internal/r3/persistence")["rejected_age"] == 1, "faltó el conteo de backpressure")
            print(f"PASS cola >20 s: {metrics['oldest_pending_age_ms']} ms, primer intento pendiente, 503 sin pintar", flush=True)

        docker.call("network", "connect", NETWORK, app)
        docker.call("network", "disconnect", "bridge", app)
        until("Pixels no recuperó su conexión", lambda: get("/api/health")["databaseConnected"])
        board = get("/api/pixels/board")
        require({"x": first[0], "y": first[1], "color": RED} in board["pixels"], "no recuperó el píxel anterior")
        require({"x": touched[0], "y": touched[1], "color": BLUE} in board["pixels"], "snapshot pisó una actualización aceptada")
        until("escritura offline pendiente sin confirmación", lambda: confirmed(touched, BLUE))
        print("PASS recuperación sin reiniciar, fusión del canvas y lectura majority de la escritura en cola", flush=True)

        if audit:
            from prompt06_failover import exercise
            exercise(docker, sandbox, app, started, get, place, touched, [during, *extra])
        else:
            controlled_stop(docker, sandbox, app, started, place, confirmed, touched, during)

        final_write = place(shutdown, BLUE, "p05-shutdown-" + app)
        require(final_write.returncode == 0, "no se admitió el evento previo a SIGTERM")
        docker.call("stop", "--time", "12", app, timeout=20)
        require(docker.inspect(app)[0]["State"]["ExitCode"] == 0, "apagado de Pixels falló")
        until("el drenaje no confirmó el evento", lambda: confirmed(shutdown, BLUE))
        print("PASS SIGTERM y drenaje con lectura majority", flush=True)
    finally:
        if docker.inspect(app)[0]["State"]["Running"]:
            docker.call("stop", "--time", "12", app, timeout=20)
        raw = docker.call("logs", app).stdout.decode("utf-8", errors="replace")
        raw = re.sub(r"\x1b\[[0-9;]*m", "", raw)
        print("Trazas sanitizadas de Pixels:")
        for line in raw.splitlines():
            if re.search(r"snapshot persistido|conectividad MongoDB|resumen de persistencia R3|reintento de persistencia", line):
                print(line)

def controlled_stop(docker, sandbox, app, started, place, confirmed, touched, during):
    primary = current_primary(sandbox.roles())
    members = sandbox.verify()
    require(primary in members and docker.inspect(app)[0]["State"]["StartedAt"] == started,
            "identidad de PRIMARY o de Pixels cambió antes de la prueba")
    target = members[primary]["Id"]

    def restore_node():
        if not docker.inspect(target)[0]["State"]["Running"]:
            docker.call("start", target)
        return docker.inspect(target)[0]["State"]["Running"]

    try:
        docker.call("stop", "--time", "0", target)
        result = place(during, BLUE, "p05-failover-" + app)
        require(result.returncode == 0 and json.loads(result.stdout)["success"], "escritura no admitida tras detener PRIMARY")
        elected = until("no se eligió un PRIMARY entre los supervivientes",
                        lambda: (p if (p := current_primary(sandbox.roles())) and p != primary else None))
        until("escritura de failover sin confirmación", lambda: confirmed(during, BLUE))
        require(confirmed(touched, BLUE), "desapareció el píxel confirmado antes del fallo")
        require(docker.inspect(app)[0]["State"]["StartedAt"] == started, "Pixels se reinició")
        print(f"PASS failover preliminar {primary} → {elected}; lectura majority previa y posterior, mismo proceso Pixels", flush=True)
    finally:
        until("no fue posible restaurar el contenedor del sandbox", restore_node, seconds=18)
    restored = until("el miembro detenido no se reintegró",
                     lambda: (roles if len(roles := sandbox.roles()) == 3 and roles.get(primary) == "SECONDARY" else None))
    print(f"PASS reintegración: {restored}", flush=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context")
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--image", default="collaboard-r3-pixels:prompt05")
    parser.add_argument("--audit", action="store_true", help="modo R3 06.1 con SIGKILL y cronometraje")
    args = parser.parse_args()
    docker = Docker(args.context)
    try:
        smoke(docker, Sandbox(docker, read_env(args.env_file)), args.image, audit=args.audit)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"FAIL smoke Prompt 05: {error}" if type(error) is RuntimeError else
              f"FAIL smoke Prompt 05: {type(error).__name__}")
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
