"""Cronometraje preliminar de rs0. No ejecuta Compose durante el fallo."""
import json
import queue
import shlex
import subprocess
import threading
import time

BLUE = "#0EA5E9"


def require(ok, description):
    if not ok:
        raise RuntimeError(description)


def until(description, probe, seconds=35):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = probe()
            if value:
                return value
        except (ValueError, RuntimeError, StopIteration, subprocess.TimeoutExpired):
            pass
        time.sleep(0.15)
    raise RuntimeError(description)


def primary(roles):
    return next((name for name, state in roles.items() if state == "PRIMARY"), None)


def observer(docker, sandbox, survivors, coordinate):
    # Direct probes keep topology observation independent of the application's SDAM.
    credentials = sandbox.pixels.split("@", 1)[0]
    uris = [
        f"{credentials}@{name}:27017/collaboard_pixels?"
        "authSource=collaboard_pixels&directConnection=true&serverSelectionTimeoutMS=800"
        "&connectTimeoutMS=500&socketTimeoutMS=1200"
        for name in survivors
    ]
    query = json.dumps(dict(zip(("x", "y"), coordinate)))
    script = f"""
    try {{
        const dbs = {json.dumps(uris)}.map(uri=>new Mongo(uri).getDB("collaboard_pixels"));
        for (const db of dbs) db.runCommand({{hello:1}});
        print(JSON.stringify({{phase:"ready"}}));
        const deadline = Date.now() + 45000;
        let elected = null;
        while (Date.now() < deadline) {{
            if (elected === null) {{
                for (const db of dbs) {{
                    const hello = db.runCommand({{hello:1}});
                    if (hello.isWritablePrimary) {{
                        elected = db;
                        print(JSON.stringify({{phase:"T1", ms:Date.now(), member:hello.me}}));
                        break;
                    }}
                }}
            }} else {{
                try {{
                    const result = elected.runCommand({{find:"pixels", filter:{query}, limit:1,
                        readConcern:{{level:"majority"}}, maxTimeMS:1200}});
                    if (result.cursor.firstBatch.length) {{
                        print(JSON.stringify({{phase:"T3", ms:Date.now()}}));
                        quit(0);
                    }}
                }} catch (_) {{}}
            }}
            sleep(100);
        }}
    }} catch (_) {{}}
    quit(1);
    """
    origin = sandbox.nodes[next(iter(survivors))]["Id"]
    process = subprocess.Popen(docker.command + ["exec", "-i", origin, "timeout", "55s",
        "mongosh", "--norc", "--quiet", "--nodb", "--file", "/dev/stdin"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    process.stdin.write(script.encode("utf-8"))
    process.stdin.close()
    updates = queue.Queue()

    def read():
        for line in process.stdout:
            try:
                updates.put(json.loads(line))
            except ValueError:
                pass
        updates.put(None)

    threading.Thread(target=read, daemon=True).start()
    return process, updates


def expect_update(updates, label):
    try:
        event = updates.get(timeout=50)
    except queue.Empty as error:
        raise RuntimeError(f"observador sin marca {label}") from error
    require(event and event.get("phase") == label, f"observador sin marca {label}")
    return event


def post_batch(docker, app, coordinates):
    endpoint = "http://127.0.0.1:8000/api/pixels/place"
    commands = []
    for i, (x, y) in enumerate(coordinates):
        payload = json.dumps({"x": x, "y": y, "color": BLUE, "user_id": f"{app}-batch-{i}"})
        commands.append("wget -qO /dev/null --header 'Content-Type: application/json' "
                        f"--post-data {shlex.quote(payload)} {endpoint}")
    docker.call("exec", "-i", app, "sh", "-se", stdin="\n".join(commands) + "\n", timeout=15)


def exercise(docker, sandbox, app, started, get, place, earlier, batch):
    require(len(batch) == 100, "el smoke exige un lote de 100 coordenadas únicas")
    lost = primary(sandbox.roles())
    members = sandbox.verify()
    require(lost in members, "no hay PRIMARY verificado en el sandbox")
    victim = members[lost]
    target = victim["Id"]
    policy = victim["HostConfig"]["RestartPolicy"]
    restart = policy["Name"] or "no"
    if restart == "on-failure" and policy["MaximumRetryCount"]:
        restart += f":{policy['MaximumRetryCount']}"
    survivors = [name for name in members if name != lost]
    process, updates = observer(docker, sandbox, survivors, batch[1])
    old_metrics = get("/internal/r3/persistence")
    stopped = False
    try:
        expect_update(updates, "ready")
        docker.call("update", "--restart=no", target)
        require(primary(sandbox.roles()) == lost, "el PRIMARY cambió antes de la inyección")
        placed = place(batch[0], BLUE, app + "-already-pending")
        require(placed.returncode == 0, "no se admitió el evento anterior al fallo")
        before = get("/internal/r3/persistence")
        require(before["pending"] > 0, "no había una escritura pendiente antes del SIGKILL")
        since = time.time() - 2
        stopped = True
        docker.call("kill", "--signal", "KILL", target)
        post_batch(docker, app, batch[1:])
        elected = expect_update(updates, "T1")
        durable = expect_update(updates, "T3")
        events = docker.call("events", "--since", f"{since:.3f}", "--until", f"{time.time():.3f}",
                             "--filter", f"container={target}", "--filter", "event=die",
                             "--format", "{{json .}}").stdout.splitlines()
        killers = [json.loads(line) for line in events]
        matching = [event for event in killers if event.get("Actor", {}).get("Attributes", {}).get("exitCode") == "137"]
        require(matching, "Docker no registró el evento die con código 137")
        t0 = matching[-1]["timeNano"] // 1_000_000
        require(t0 <= elected["ms"] <= durable["ms"], "orden temporal T0/T1/T3 incompatible")
        target_state = docker.inspect(target)[0]["State"]
        require(not target_state["Running"] and target_state["StartedAt"] == victim["State"]["StartedAt"],
                "se reinició el PRIMARY anterior durante la condición degradada")
        terminal = until("no se confirmaron los 100 eventos antes de restaurar el nodo",
                         lambda: (m if (m := get("/internal/r3/persistence"))["confirmed"] - old_metrics["confirmed"] == 100 else None))
        require(terminal["failed"] == old_metrics["failed"] and terminal["unknown"] == old_metrics["unknown"],
                "la cohorte contiene fallos o resultados ambiguos")
        actual = sandbox.colors([earlier, *batch])
        expected = {tuple(coord) for coord in [earlier, *batch]}
        require(len(actual) == len(expected) and {(i["x"], i["y"]) for i in actual if i["color"] == BLUE} == expected,
                "la cohorte no coincide con los documentos majority, o hay duplicados")
        require(docker.inspect(app)[0]["State"]["StartedAt"] == started, "la API Pixels se reinició")
        retries = terminal["retries"] - old_metrics["retries"]
        transient = terminal["transient"] - old_metrics["transient"]
        print(f"T0={t0} ms (die 137), T1={elected['ms']} ms ({elected['member']}), T3={durable['ms']} ms")
        print(f"Elección preliminar={elected['ms'] - t0} ms; primera observación durable posterior={durable['ms'] - t0} ms")
        print(f"PASS mayoría con PRIMARY original detenido: 100/100, sin duplicados; reintentos={retries}, transitorios={transient}, unknown=0")
        print("PASS reintento de aplicación observado" if retries else "Reintento de aplicación en SIGKILL: NOT OBSERVED")
    finally:
        try:
            if stopped:
                until("no se pudo restaurar el miembro", lambda: docker.inspect(target)[0]["State"]["Running"]
                      or bool(docker.call("start", target).stdout), seconds=18)
        finally:
            try:
                docker.call("update", f"--restart={restart}", target)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)

    def reintegrated():
        result = sandbox.mongo(
            'const members=db.runCommand({replSetGetStatus:1}).members;'
            f'const node=members.find(m=>m.name==={json.dumps(lost + ":27017")});'
            'const primary=members.find(m=>m.stateStr==="PRIMARY");'
            'return node?.stateStr==="SECONDARY" && node.health===1 && primary && '
            'Math.abs(primary.optimeDate.getTime()-node.optimeDate.getTime())<1000 ? Date.now() : null;',
            administrative=True)
        return result

    t4 = until("el miembro original no se reintegró con retraso menor a 1 s", reintegrated)
    print(f"T4={t4} ms: {lost} SECONDARY, retraso optime <1 s, política {restart} restaurada")
