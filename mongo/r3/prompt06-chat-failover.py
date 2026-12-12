#!/usr/bin/env python3
"""Controlled SIGKILL for the Java integration fixture in p4r3cluster."""
import argparse
import json
import os
import re
import runpy
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from prompt06_failover import primary, require, until

BASE = runpy.run_path(str(Path(__file__).with_name("prompt05-smoke.py")))


def run(context, env_file):
    docker = BASE["Docker"](context)
    values = BASE["read_env"](env_file)
    sandbox = BASE["Sandbox"](docker, values)
    sandbox.verify()
    app = "p4r3cluster-chat-kill-" + uuid4().hex[:8]
    source = Path("chat-module").resolve()
    runner = """for step in $(seq 1 25); do getent hosts pixels-nosqldb >/dev/null && break; sleep 1; done
getent hosts pixels-nosqldb >/dev/null
cp -R /source/src /workspace/src
cp /source/pom.xml /workspace/pom.xml
mvn -B -ntp '-Dtest=ChatR3IntegrationTest#recoversConfirmedWritesAfterSandboxPrimaryIsKilled' test"""
    docker.call("run", "-d", "--pull=never", "--name", app, "--network", "bridge",
                "--label", "com.collaboard.r3.prompt=master", "--label", "com.collaboard.r3.project=p4r3cluster",
                "--cpus", "2", "--memory", "900m", "--tmpfs", "/workspace", "--tmpfs", "/root/.m2",
                "--mount", f"type=bind,source={source},target=/source,readonly", "-w", "/workspace",
                "-e", "TEST_R3_CHAT_MONGO_URI", "-e", "TEST_R3_CHAT_FAILOVER", "-e", "JAVA_TOOL_OPTIONS",
                "maven:3.9.11-eclipse-temurin-21", "bash", "-ec", runner,
                env={**os.environ, "TEST_R3_CHAT_MONGO_URI": BASE["uri"](values, "CHAT_MONGO", "chat"),
                     "TEST_R3_CHAT_FAILOVER": "true", "JAVA_TOOL_OPTIONS": "-Xmx470m -XX:ActiveProcessorCount=2"})

    def logs():
        result = docker.call("logs", app)
        return re.sub(r"mongodb(?:\+srv)?://[^\s\"']+", "[URI-MongoDB]",
                      (result.stdout + result.stderr).decode("utf-8", errors="replace"))

    def marker(name, value):
        docker.call("exec", "-i", app, "sh", "-ec",
                    f"cat > /tmp/{name}.part; mv /tmp/{name}.part /tmp/{name}", stdin=str(value))

    try:
        docker.call("network", "connect", "p4r3cluster_net-mongo", app)
        until("la prueba no alcanzó R3_CHAT_READY", lambda: "R3_CHAT_READY" in logs(), seconds=110)
        started = docker.inspect(app)[0]["State"]["StartedAt"]
        lost = primary(sandbox.roles())
        members = sandbox.verify()
        require(lost in members, "no se verificó el PRIMARY del sandbox")
        victim = members[lost]
        target = victim["Id"]
        policy = victim["HostConfig"]["RestartPolicy"]
        original = policy["Name"] or "no"
        if original == "on-failure" and policy["MaximumRetryCount"]:
            original += f":{policy['MaximumRetryCount']}"
        stopped = False
        try:
            docker.call("update", "--restart=no", target)
            require(primary(sandbox.roles()) == lost, "el PRIMARY cambió antes del SIGKILL")
            since = time.time() - 1
            stopped = True
            docker.call("kill", "--signal", "KILL", target)
            events = docker.call("events", "--since", f"{since:.3f}", "--until", f"{time.time():.3f}",
                                 "--filter", "container=" + target, "--filter", "event=die",
                                 "--format", "{{json .}}").stdout.splitlines()
            matching = [e for e in map(json.loads, events) if e["Actor"]["Attributes"].get("exitCode") == "137"]
            require(matching, "Docker no registró el die 137 de Chat")
            t0 = matching[-1]["timeNano"] // 1_000_000
            marker("r3-chat-killed", t0)
            elected = until("no apareció un PRIMARY después del SIGKILL",
                            lambda: (p if (p := primary(sandbox.roles())) != lost else None))
            require(elected in members, "el nuevo PRIMARY no estaba en el sandbox")
            t1 = sandbox.mongo("return Date.now();", administrative=True)
            match = until("Chat no confirmó un 201 posterior con mayoría",
                          lambda: re.search(r"R3_CHAT_T2 (\d+) sent=(\d+) client_id=(\S+) message_id=(\S+)", logs()))
            t2, sent = int(match[1]), int(match[2])
            require(t0 <= sent <= t2, "el mensaje se envió antes del SIGKILL")
            verify = docker.inspect(target)[0]["State"]
            require(not verify["Running"] and verify["StartedAt"] == victim["State"]["StartedAt"],
                    "el miembro original volvió antes de confirmar el mensaje")
            require(docker.inspect(app)[0]["State"]["StartedAt"] == started, "la API de Chat se reinició")
        finally:
            try:
                if stopped:
                    until("no se pudo restaurar el contenedor", lambda: docker.inspect(target)[0]["State"]["Running"]
                          or bool(docker.call("start", target).stdout), seconds=15)
            finally:
                docker.call("update", f"--restart={original}", target)

        def caught_up():
            return sandbox.mongo(
                "const s=db.runCommand({replSetGetStatus:1}); const p=s.members.find(n=>n.stateStr==='PRIMARY'); "
                f'const n=s.members.find(n=>n.name==={json.dumps(lost + ":27017")}); '
                "return p && n && n.stateStr==='SECONDARY' && n.health===1 && "
                "Math.abs(p.optimeDate.getTime()-n.optimeDate.getTime())<1000 ? Date.now() : null;",
                administrative=True)
        t4 = until("no se reintegró el miembro", caught_up)
        marker("r3-chat-rejoined", t4)
        status = docker.call("wait", app, timeout=35).stdout.decode().strip()
        output = logs()
        require(status == "0" and "R3_CHAT_MAJORITY_BEFORE_AND_AFTER 2/2 duplicates=0" in output,
                "falló la reconciliación de Chat")
        print(f"T0={t0} ms (die 137, {lost}), T1 observado={t1} ms ({elected}), T2={t2} ms, T4={t4} ms")
        print(f"Chat T2−T0={t2-t0} ms, primer envío observado {sent-t0} ms tras T0; mismo proceso")
        print("Se verificó mayoría antes de reanudar el nodo y se reconciliaron los dos identificadores tras T4.")
    finally:
        if docker.inspect(app)[0]["State"]["Running"]:
            docker.call("stop", "-t", "4", app, timeout=12)
        for line in logs().splitlines():
            if re.search(r"R3_CHAT_|Tests run:|BUILD SUCCESS|BUILD FAILURE|^\[ERROR\]", line):
                print(line)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context")
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args.context, args.env_file)
    except (ValueError, OSError, RuntimeError, StopIteration, subprocess.TimeoutExpired) as error:
        print(f"FAIL Chat SIGKILL: {error}" if type(error) is RuntimeError
              else f"FAIL Chat SIGKILL: {type(error).__name__}")
        raise SystemExit(1)
