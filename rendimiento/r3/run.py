#!/usr/bin/env python3
"""Ejecuta una repetición del banco R3 en un fixture Compose de Ubuntu."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import socket
from datetime import datetime, timezone
import threading
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4

from results import GOOD, clock_anchor, election, epoch_to_mono, queue_state, summarize


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
HELPERS = runpy.run_path(str(ROOT / "mongo/r3/prompt05-smoke.py"))
SERVICES = HELPERS["SERVICES"]
LABEL, SVC_LABEL = HELPERS["LABEL"], HELPERS["SVC_LABEL"]
LIMITS = {"reverse-proxy": {"LIMIT_CONN_PER_IP": "6000", "LIMIT_CONN_WS_PER_IP": "6000"},
          "gateway": {"RATE_LIMIT_API": "20000r/s", "RATE_LIMIT_API_BURST": "6000",
                      "LIMIT_CONN_WS_PER_IP": "6000"}}
BENCH_LABEL = "org.collaboard.r3.benchmark"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def rows(path, run=None):
    if not path.exists():
        return
    with path.open(encoding="utf-8", errors="replace") as file:
        for line in file:
            try:
                message = re.search(r'\bmsg=("(?:(?:\\.)|[^"\\])*")', line)
                if message:
                    line = json.loads(message[1])
                start = line.find("{")
                if start < 0:
                    continue
                row = json.JSONDecoder().raw_decode(line[start:])[0]
            except ValueError:
                continue
            if isinstance(row, dict) and (run is None or row.get("run") == run):
                yield row


def wait_for(probe, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        item = probe()
        if item is not None:
            return item
        time.sleep(.1)
    return None


def protect_path(path):
    require(path.is_file(), f"archivo requerido: {path.name}")
    require(os.name != "posix" or path.stat().st_mode & 0o077 == 0, f"usar modo 0600: {path.name}")


def cpu_set(value):
    result = set()
    for item in value.split(",") if value else ():
        start, _, end = item.partition("-")
        result.update(range(int(start), int(end or start) + 1))
    return result


class Fixture:
    def __init__(self, args):
        self.docker = HELPERS["Docker"](args.context)
        self.control = args.condition in {"A", "A0"}
        self.replicated = args.condition != "A0"
        self.project = "p4r3control" if self.control else "p4r3cluster"
        self.members = SERVICES[:1] if self.control else SERVICES
        self.nodes = {name: self.find(name) for name in self.members}
        self.apps = {name: self.find(name) for name in ("pixels-api", "chat-api")}
        self.edges = {name: self.find(name) for name in LIMITS}
        self.proxy = self.edges["reverse-proxy"]
        self.targets = {**self.nodes, **self.apps, **self.edges}
        require(all(node["State"]["Running"] for node in self.targets.values()), "arrancar primero el fixture completo")
        for name, expected in LIMITS.items():
            node = self.edges[name]["Config"]
            config = dict(entry.split("=", 1) for entry in node["Env"] if "=" in entry)
            require(node["Labels"].get(BENCH_LABEL) == "v1"
                    and all(config.get(k) == v for k, v in expected.items()),
                    f"falta el overlay experimental en {name}")
        values = HELPERS["read_env"](args.env_file)
        if self.control:
            seed = self.nodes[SERVICES[0]]
            mount = next(m for m in seed["Mounts"] if m["Destination"] == "/data/db")
            expected = "p4r3control_mongo_r3_control_data" if self.replicated else "p4r3control_a0_mongo"
            require(mount.get("Name") == expected and not seed["HostConfig"]["PortBindings"],
                    "volumen o puertos del control distintos del modelo")
            self.sandbox = None
        else:
            self.sandbox = HELPERS["Sandbox"](self.docker, values)
            self.sandbox.verify()

    def verify_tls_origin(self, url):
        require(url.hostname in {"localhost", "127.0.0.1"}, "usar el origen TLS de loopback")
        ports = self.proxy["NetworkSettings"]["Ports"].get("443/tcp") or []
        require(bool(ports) and all(binding["HostIp"] == "127.0.0.1" for binding in ports)
                and any(binding["HostPort"] == str(url.port or 443) for binding in ports),
                "el reverse proxy experimental debe publicar HTTPS sólo en loopback")

    def find(self, service):
        result = self.docker.call("ps", "-aq", "--filter", f"label={LABEL}={self.project}",
                                  "--filter", f"label={SVC_LABEL}={service}").stdout.split()
        require(len(result) == 1, f"se esperaba un solo contenedor Compose para {service}")
        node = self.docker.inspect(result[0].decode())[0]
        labels = node["Config"]["Labels"]
        require(labels.get(LABEL) == self.project and labels.get(SVC_LABEL) == service, "etiquetas Compose inconsistentes")
        return node

    def verify_cpus(self, observer_cpus):
        generator = set(os.sched_getaffinity(0))
        reserved = cpu_set(observer_cpus)
        require(reserved and not (reserved & generator),
                "fijar la afinidad del generador con taskset fuera de los CPU del observador")
        for name, node in self.targets.items():
            assigned = cpu_set(node["HostConfig"].get("CpusetCpus", ""))
            require(assigned and not (assigned & (reserved | generator)),
                    f"fijar CPU de {name} fuera de generador y observador")

    def pixels_metrics(self):
        response = self.docker.call("exec", self.apps["pixels-api"]["Id"], "wget", "-qO-",
                                    "http://127.0.0.1:8000/internal/r3/persistence", timeout=3, check=False)
        return json.loads(response.stdout) if response.returncode == 0 else None

    def stats(self, observer_name, path):
        active = self.docker.call("ps", "-q", "--no-trunc", "--filter", f"label={LABEL}={self.project}")
        ids = [node["Id"] for node in self.targets.values() if node["Id"].encode() in active.stdout.split()]
        if observer_name:
            ids.append(observer_name)
        stats = self.docker.call("stats", "--no-stream", "--format", "{{json .}}", *ids, timeout=6, check=False)
        record = {"clock": clock_anchor(), "docker": [json.loads(line) for line in stats.stdout.splitlines()],
                  "pixels": self.pixels_metrics() if self.replicated else None,
                  "stats_exit": stats.returncode}
        with path.open("a", encoding="utf-8") as output:
            print(json.dumps(record), file=output)

    def access_limits(self, run, start_ms):
        blocked = set()
        forwarded = set()
        for name, node in self.edges.items():
            logs = self.docker.call("logs", "--since", str(start_ms // 1000 - 1), node["Id"], timeout=30)
            for line in logs.stdout.decode(errors="replace").splitlines():
                result = re.search(r'"\s+429 rid=([A-Za-z0-9.-]+) .*? us=(\S+)', line)
                if result and result[1].startswith(run + "-"):
                    if result[2] == "-":
                        blocked.add(result[1])
                    elif name == "gateway":
                        forwarded.add(result[1])
        return blocked, forwarded


def observer_uris(path, members, replicated, services):
    protect_path(path)
    values = HELPERS["read_env"](path)
    hosts = ",".join(service + ":27017" for service in members)
    topology = "replicaSet=rs0" if replicated else "directConnection=true"
    uris = {}
    for key in ("status", *services):
        database = {"status": "admin", "pixels": "collaboard_pixels", "chat": "chat"}[key]
        prefix = f"R3_OBSERVER_{key.upper()}"
        account = quote(values[prefix + "_USER"], safe="")
        password = quote(values[prefix + "_PASSWORD"], safe="")
        uris[key] = f"mongodb://{account}:{password}@{hosts}/{database}?authSource={database}&{topology}"
    return uris


class Observer:
    def __init__(self, process, name, path):
        self.process, self.name, self.path = process, name, path
        self.offset = 0
        self.control = []

    def send(self, **data):
        require(self.process.poll() is None, "observador terminó antes de responder")
        self.process.stdin.write((json.dumps(data) + "\n").encode())
        self.process.stdin.flush()

    def matching(self, condition, seconds):
        def read():
            with self.path.open("rb") as source:
                source.seek(self.offset)
                for line in source:
                    if not line.endswith(b"\n"):
                        break
                    self.offset += len(line)
                    item = json.loads(line)
                    if item["kind"] != "commit":
                        self.control.append(item)
            return next((item for item in self.control if condition(item)), None)
        return wait_for(read, seconds)


@contextmanager
def observing(fixture, args, run, services, evidence):
    name = f"{fixture.project}-observer-{run}"
    network = f"{fixture.project}_net-mongo"
    current = json.loads(fixture.docker.call("network", "inspect", network).stdout)[0]
    require(current["Internal"] and current["Labels"].get(LABEL) == fixture.project, "net-mongo incorrecta")
    uris = observer_uris(args.observer_env, fixture.members, fixture.replicated, services)
    path = evidence / "majority.jsonl"
    command = fixture.docker.command + ["run", "--rm", "-i", "--pull=never", "--name", name,
        "--label", f"{BENCH_LABEL}={run}", "--network", network, "--cpus", "0.50",
        "--cpuset-cpus", args.observer_cpus, "--memory", "192m", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", args.observer_image]
    with path.open("wb") as output, (evidence / "observer.stderr").open("wb") as errors:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=output, stderr=errors)
        observer = Observer(proc, name, path)
        try:
            local_clock = clock_anchor()
            observer.send(uris=uris, run=run, board=args.chat_board, services=services,
                          streaming=fixture.replicated and not args.without_stream)
            identity = observer.matching(lambda item: item["kind"] == "identity", 15)
            require(identity and identity["version"] == "7.0.43"
                    and identity["set"] == ("rs0" if fixture.replicated else None), "versión o topología MongoDB inválida")
            require(abs((identity["utc"] - identity["mono"]) - (local_clock["utc"] - local_clock["mono"]))
                    <= 20_000_000, "el observador y el host no comparten el mismo reloj monotónico")
            require(all(observer.matching(lambda item: item["kind"] == "ready" and item["service"] == service, 10)
                        for service in services), "el observador no abrió los flujos de lectura")
            yield observer
        finally:
            if proc.poll() is None:
                try:
                    observer.send(op="stop")
                    proc.wait(timeout=8)
                except (OSError, RuntimeError, subprocess.TimeoutExpired):
                    fixture.docker.call("stop", "-t", "2", name, timeout=8, check=False)
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=5)
            proc.stdin.close()


class Fault:
    def __init__(self, fixture):
        self.fixture, self.docker = fixture, fixture.docker
        self.target = self.policy = self.record = None

    def apply(self, service, expected, anchor):
        sandbox = self.fixture.sandbox
        node = sandbox.verify()[service]
        require(sandbox.roles().get(service) == expected, f"rol incorrecto antes de actuar sobre {service}")
        policy = node["HostConfig"]["RestartPolicy"]
        self.target, self.policy = node["Id"], policy["Name"] or "no"
        if self.policy == "on-failure" and policy["MaximumRetryCount"]:
            self.policy += f":{policy['MaximumRetryCount']}"
        self.docker.call("update", "--restart=no", self.target)
        if expected == "SECONDARY":
            self.docker.call("stop", "-t", "6", self.target, timeout=12)
            return
        require(sandbox.roles().get(service) == "PRIMARY", "el PRIMARY cambió antes del SIGKILL")
        lower = clock_anchor()
        self.docker.call("kill", "--signal", "KILL", self.target)
        upper = clock_anchor()

        def find_death():
            seconds, nanos = divmod(time.time_ns(), 1_000_000_000)
            logged = self.docker.call("events", "--since", str(lower["utc"] // 1_000_000_000 - 1),
                                      "--until", f"{seconds}.{nanos:09}", "--filter", "container=" + self.target,
                                      "--filter", "event=die", "--format", "{{json .}}", timeout=4).stdout.splitlines()
            return next((event for event in map(json.loads, logged)
                         if event["Actor"]["Attributes"].get("exitCode") == "137"
                         and event["timeNano"] >= lower["utc"]), None)

        death = wait_for(find_death, 2)
        require(death is not None, "faltó el evento Docker die/137 de este intento")
        utc = death["timeNano"]
        mono = epoch_to_mono(utc, anchor)
        require(lower["mono"] - 20_000_000 <= mono <= time.perf_counter_ns() + 20_000_000,
                "ancla de T0 incompatible")
        self.record = {"utc": utc, "mono": mono, "signal": "SIGKILL", "host": service,
                       "command_started": lower, "command_returned": upper}

    def restore(self):
        if not self.target:
            return
        target = self.target
        self.docker.call("update", f"--restart={self.policy}", target)
        if not self.docker.inspect(target)[0]["State"]["Running"]:
            self.docker.call("start", target)
        self.target = None


def phase(args, evidence, mode, run_id, token):
    console = evidence / f"{mode}.console.log"
    env = {**os.environ, "R3_PHASE": mode, "R3_PIXELS_VUS": str(args.vus),
           "R3_CHAT_VUS": str(args.chat_vus or args.vus), "R3_RUN_ID": run_id,
           "R3_CHAT_BOARD": args.chat_board or "", "R3_CHAT_TOKEN": token,
           "R3_BASE_URL": args.base_url.rstrip("/"), "R3_GATEWAY_PROBE": args.gateway_probe,
           "SSL_CERT_FILE": str(args.ca_file.resolve())}
    with (evidence / f"{mode}.k6.log").open("wb") as log:
        load = subprocess.Popen(["k6", "run", "--quiet", "--console-output", str(console),
                                 str(HERE / "workloads" / f"{args.workload}.js")],
                                env=env, stdout=log, stderr=subprocess.STDOUT)
    return load, console


def sample_resources(fixture, observer, evidence, stop):
    path = evidence / "resources.jsonl"
    while not stop.is_set():
        try:
            fixture.stats(observer.name if observer else None, path)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            with path.open("a", encoding="utf-8") as output:
                print(json.dumps({"clock": clock_anchor(), "sample_error": type(error).__name__}), file=output)
        stop.wait(4)


def request_data(path, run_id, services, starts):
    return {service: [item for item in rows(path, run_id)
                      if item["service"] == service and "sent" in item
                      and starts[service] <= item["sent"] < starts[service] + 60_000]
            for service in services}


def run_iteration(args, fixture, evidence, run_id, services, victim, observer, token):
    warm, warm_path = phase(args, evidence, "warmup", "wu-" + uuid4().hex[:12], token)
    try:
        require(warm.wait(timeout=32) in {0, 99}, "warm-up k6 falló")
    finally:
        if warm.poll() is None:
            warm.kill()
            warm.wait(timeout=5)
    require(all(any(item.get("status") in GOOD.get(name, {200, 404})
                    for item in rows(warm_path) if item.get("service") == name) for name in services),
            "el warm-up no obtuvo respuestas válidas en cada escenario")
    observe_queue = "pixels" in services and fixture.replicated
    before = (wait_for(lambda: finished_queue(fixture), args.drain_timeout) if observe_queue else None)
    if observe_queue:
        require(before is not None, "INCOMPLETE: warm-up no drenado")
    elif "pixels" in services:
        time.sleep(5)  # A0 carece de contadores: aislamiento de coordenadas y reconciliación posterior.
    clock = clock_anchor()
    fault = Fault(fixture)
    started = {}
    load, console = phase(args, evidence, "measure", run_id, token)
    resources_stop = threading.Event()
    sampler = threading.Thread(target=sample_resources, args=(fixture, observer, evidence, resources_stop), daemon=True)
    sampler.start()
    try:
        def initial():
            starts = {row["service"]: row["started"] for row in rows(console, run_id) if "started" in row}
            return starts if set(starts) == set(services) else None

        started = wait_for(initial, 12)
        require(started, "k6 no registró el inicio de todos los escenarios")
        start_ns = epoch_to_mono(min(started.values()) * 1_000_000, clock)
        deadline = time.monotonic() + 76
        if args.condition == "D":
            wake = start_ns + 17_000_000_000
            while load.poll() is None and time.perf_counter_ns() < wake:
                time.sleep(.05)
            keep = [host + ":27017" for host in fixture.members if host != victim]
            observer.send(op="hello", hosts=keep)
            while load.poll() is None and time.perf_counter_ns() < start_ns + 20_000_000_000:
                time.sleep(.025)
            require(load.poll() is None, "k6 terminó antes del fallo")
            fault.apply(victim, "PRIMARY", clock)
            observer.matching(lambda item: item["kind"] == "hello" and item.get("primary")
                              and item["started"] >= fault.record["mono"], 20)
            observer.send(op="stop_hello")
        exit_code = load.wait(timeout=max(.1, deadline - time.monotonic()))
        require(exit_code in {0, 99}, f"k6 terminó con código {exit_code}")
        requests = request_data(console, run_id, services, started)
        require(all(requests.values()), "algún escenario no registró solicitudes")
        drain_start = time.perf_counter_ns()
        after = None
        if observe_queue:
            after = wait_for(lambda: finished_queue(fixture), args.drain_timeout) or safe_metrics(fixture)
        queue_end = time.perf_counter_ns()
        t4 = None
        if fault.target:
            fault.restore()
            observer.send(op="rejoin", host=victim + ":27017")
            t4 = observer.matching(lambda item: item["kind"] in {"reintegrated", "rejoin_error"}, 37)
            if t4 and t4["kind"] != "reintegrated":
                t4 = None
        final = {}
        reconcile_start = time.perf_counter_ns()
        if observer:
            operations = {service: [row for row in items if row["status"] in GOOD[service]]
                          for service, items in requests.items()}
            legacy_seconds = args.drain_timeout if not fixture.replicated else 0
            observer.send(op="reconcile", label="drained", operations=operations, legacy_seconds=legacy_seconds)
            result = observer.matching(lambda item: item["kind"] == "final", args.drain_timeout + 4)
            final = result["values"] if result else {}
        reconcile_ns = time.perf_counter_ns() - reconcile_start
        stream = list(rows(observer.path)) if observer and fixture.replicated and not args.without_stream else None
        end_clock = clock_anchor()
        clock_drift = abs((clock["utc"] - clock["mono"]) - (end_clock["utc"] - end_clock["mono"]))
        elected = election(stream or [], fault.record["mono"]) if fault.record else None
        election_valid = bool(elected and elected["resolution_bound_ms"] is not None
                              and elected["resolution_bound_ms"] <= 100 and clock_drift <= 20_000_000)
        blocked, forwarded = fixture.access_limits(run_id, min(started.values()))
        rejected = {f"{run_id}-{name}-{item['seq']}" for name, items in requests.items()
                    for item in items if item["status"] == 429}
        unknown_429 = sorted(rejected - blocked - forwarded)
        reports = {name: summarize(name, items, stream, final.get(name, []), started[name],
                                   clock, fault.record, elected if election_valid else None, t4)
                   for name, items in requests.items()}
        queue = queue_state(before, after) if observe_queue else None
        samples = [row for row in rows(evidence / "resources.jsonl") if row.get("docker")]
        observer_usage = [entry for row in samples for entry in row["docker"]
                          if observer and entry.get("Name") == observer.name]
        restarted = [name for name, old in fixture.targets.items() if name not in fixture.nodes
                     and fixture.find(name)["State"]["StartedAt"] != old["State"]["StartedAt"]]
        complete = not (restarted or blocked or unknown_429 or clock_drift > 20_000_000)
        complete &= bool(samples and (observer is None or observer_usage))
        if observe_queue:
            complete &= bool(queue.get("balanced") and queue["drained"] and queue.get("unknown") == 0)
        if args.workload != "gateway":
            complete &= all(name in final and not report["unconfirmed_sequences"]
                            and not report["duplicates"] and not report["stream_errors"]
                            and not report["rpo_absent_or_changed_sequences"]
                            for name, report in reports.items())
        else:
            complete &= reports["gateway"]["expected_responses"] == reports["gateway"]["attempted"]
        if args.condition == "D":
            complete &= bool(t4) and all(report["rto_valid"] and report["rpo_prefault_count"] > 0
                                         for report in reports.values())
        return {"status": "COMPLETE" if complete else "INCOMPLETE", "run": run_id, "condition": args.condition,
                "workload": args.workload, "repetition": args.rep, "vus": args.vus, "chat_vus": args.chat_vus or args.vus,
                "gateway_probe": args.gateway_probe if args.workload == "gateway" else None,
                "window_s": 60, "warmup_s": 15, "scenario_starts_ms": started, "k6_exit": exit_code,
                "advisory_latency_threshold_met": exit_code == 0, "restart_detected": restarted,
                "clock": clock, "clock_drift_ns": clock_drift, "t0": fault.record, "t1": elected, "t4": t4,
                "election_observed_ms": (elected["mono"] - fault.record["mono"]) / 1e6 if election_valid else None,
                "reintegration_observed_ms": (t4["mono"] - fault.record["mono"]) / 1e6 if fault.record and t4 else None,
                "queue": queue, "drain_ms": (queue_end - drain_start) / 1e6 if observe_queue else None,
                "reconcile_ms": reconcile_ns / 1e6, "observer_streaming": stream is not None,
                "resource_samples": len(samples), "observer_resource_samples": len(observer_usage),
                "gateway_429": sorted(blocked),
                "unclassified_429": unknown_429, "services": reports}
    finally:
        resources_stop.set()
        if load.poll() is None:
            load.kill()
            load.wait(timeout=5)
        try:
            fault.restore()
        finally:
            sampler.join(timeout=15)


def safe_metrics(fixture):
    try:
        return fixture.pixels_metrics()
    except (ValueError, subprocess.TimeoutExpired):
        return None


def finished_queue(fixture):
    metrics = safe_metrics(fixture)
    return metrics if metrics is not None and metrics["pending"] == 0 else None


def run(args):
    url = urlsplit(args.base_url)
    require(sys.platform.startswith("linux"), "ejecutar las mediciones en Linux con Docker Engine local")
    require(url.scheme == "https" and not url.username and not url.password and not url.query
            and not url.fragment and url.path in {"", "/"}, "origen TLS inválido")
    require(1 <= args.vus <= 2500 and (args.chat_vus is None or 1 <= args.chat_vus <= 2500),
            "el fixture admite 1–2500 VUs por escenario")
    require(5 <= args.drain_timeout <= 180, "drenaje permitido de 5–180 s")
    require(args.condition not in {"C", "D"} or args.allow_fault, "C/D requieren --allow-fault de laboratorio")
    require(args.workload != "gateway" or args.condition in {"A0", "A", "B"}, "sonda de gateway en condiciones estables")
    require(not args.without_stream or args.condition == "B" and args.workload != "gateway",
            "--without-stream se reserva para el piloto de interferencia en B")
    cloud = socket.gethostname().split(".", 1)[0] == "collaboard-r3"
    require(not (cloud and args.workload == "mixed"), "Azure requiere campañas separadas para Chat y Pixels")
    require(not cloud or args.chat_vus is None, "Azure usa --vus para el escenario individual admitido")
    # Piloto preliminar (Prompt 21.1): sin control de créditos, nunca entra al ledger ni a la campaña.
    require(not args.preliminary_no_credit or cloud and args.rep == 1 and not args.azure_admission,
            "--preliminary-no-credit: sólo pilotos rep 1 en collaboard-r3 y sin admisión Azure")
    require(not cloud or args.workload == "gateway" or args.azure_admission or args.preliminary_no_credit,
            "falta admisión Azure Monitor actual para este bloque")
    require(not args.azure_admission or cloud and args.workload in {"pixels", "chat"},
            "la admisión Azure se reserva para un escenario individual en collaboard-r3")
    require(args.ca_file.is_file(), "CA TLS no encontrada")
    require(args.workload == "gateway" or args.observer_env, "falta --observer-env")
    services = ("pixels", "chat") if args.workload == "mixed" else (args.workload,)
    token = ""
    if "chat" in services:
        require(args.token_file and args.chat_board and re.fullmatch("[A-Za-z0-9_-]{1,64}", args.chat_board),
                "Chat requiere token externo y tablero sintético válido")
        protect_path(args.token_file)
        token = args.token_file.read_text(encoding="utf-8").strip()
        require(bool(token), "solicitar un token sintético vigente")
    fixture = Fixture(args)
    fixture.verify_tls_origin(url)
    endpoint = fixture.docker.call("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").stdout
    require(endpoint.strip().startswith(b"unix://") and not os.environ.get("DOCKER_HOST"),
            "el reloj del banco requiere Docker Engine local por socket Unix")
    fixture.verify_cpus(args.observer_cpus)
    roles = fixture.sandbox.roles() if fixture.sandbox else {}
    if fixture.sandbox:
        require(sorted(roles.values()) == ["PRIMARY", "SECONDARY", "SECONDARY"], "PSS inicial no está sano")
    victim = next((name for name, role in roles.items()
                   if role == ("PRIMARY" if args.condition == "D" else "SECONDARY")), None)
    run_id = f"{args.condition.lower()}-{args.workload[:2]}-{args.vus}-{args.rep}-{uuid4().hex[:8]}"
    evidence = args.evidence_dir / run_id
    evidence.mkdir(mode=0o700, parents=True, exist_ok=False)
    result_path = evidence / "result.json"
    control = Fault(fixture)
    result = {"run": run_id, "status": "INCOMPLETE"}
    gate = None
    started_utc = datetime.now(timezone.utc)
    if args.azure_admission:
        from azure_credits import RESOURCE, utc
        gate = json.loads(args.azure_admission.read_text(encoding="utf-8"))
        slot = f"{args.condition}.{args.workload}.{args.vus}.{args.rep}"
        require(gate.get("status") == "ADMIT" and gate.get("slot") == slot
                and RESOURCE.fullmatch(gate.get("resource", ""))
                and utc(gate["admitted_utc"]) <= started_utc <= utc(gate["expires_utc"]),
                "admisión Azure expirada o de otro bloque")
    lock = None
    try:
        if cloud:
            import fcntl
            state = Path.home() / ".local/state/collaboard-r3"
            state.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = (state / "azure-campaign.lock").open("a")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.condition == "C":
            control.apply(victim, "SECONDARY", clock_anchor())
        if args.workload == "gateway":
            result = run_iteration(args, fixture, evidence, run_id, services, victim, None, token)
        else:
            with observing(fixture, args, run_id, services, evidence) as observer:
                result = run_iteration(args, fixture, evidence, run_id, services, victim, observer, token)
                if args.condition == "C":
                    control.restore()
                    observer.send(op="rejoin", host=victim + ":27017")
                    result["t4"] = observer.matching(lambda item: item["kind"] == "reintegrated", 37)
                    if not result["t4"]:
                        result["status"] = "INCOMPLETE"
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired, KeyboardInterrupt) as error:
        result = {"run": run_id, "status": "INCOMPLETE",
                  "error": str(error) if type(error) is RuntimeError else type(error).__name__}
    finally:
        restored = False
        try:
            control.restore()
            restored = True
        finally:
            if lock is not None:
                lock.close()
            if gate:
                from azure_credits import write
                write(evidence / "azure-admission.json", gate)
                write(evidence / "azure-block.json", {
                    "slot": gate["slot"], "protocol": gate["protocol"],
                    "started_utc": started_utc.isoformat(),
                    "finished_utc": datetime.now(timezone.utc).isoformat(),
                    "protocol_pass": restored and result["status"] == "COMPLETE" and not args.without_stream,
                })
            if not restored:
                result["status"] = "INCOMPLETE"
            if args.preliminary_no_credit:
                result["classification"] = "PRELIMINARY_NO_CREDIT_CONTROL"
            result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(result_path)
    return 0 if result["status"] == "COMPLETE" else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--condition", choices=("A0", "A", "B", "C", "D"), required=True)
    parser.add_argument("--workload", choices=("pixels", "chat", "mixed", "gateway"), required=True)
    parser.add_argument("--vus", type=int, required=True)
    parser.add_argument("--chat-vus", type=int)
    parser.add_argument("--rep", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--context")
    parser.add_argument("--drain-timeout", type=int, default=45)
    parser.add_argument("--observer-cpus", required=True)
    parser.add_argument("--observer-image", default="collaboard-r3-observer:19")
    parser.add_argument("--allow-fault", action="store_true")
    parser.add_argument("--without-stream", action="store_true")
    parser.add_argument("--preliminary-no-credit", action="store_true",
                        help="piloto Azure sin admisión de créditos; resultado PRELIMINARY, fuera de campaña")
    parser.add_argument("--gateway-probe", choices=("tls", "hop", "route"), default="route")
    for name in ("env-file", "ca-file", "evidence-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    for name in ("token-file", "observer-env"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--chat-board")
    parser.add_argument("--azure-admission", type=Path)
    try:
        sys.exit(run(parser.parse_args()))
    except (RuntimeError, ValueError, KeyError, OSError, StopIteration, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error) if type(error) is RuntimeError else type(error).__name__) from None


if __name__ == "__main__":
    main()
