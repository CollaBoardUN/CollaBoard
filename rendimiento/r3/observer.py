"""Observador de solo lectura en un cgroup independiente del Replica Set."""
import json
import re
import sys
import threading
import time

from pymongo import MongoClient
from pymongo.errors import PyMongoError
from pymongo.read_concern import ReadConcern


COLLECTIONS = {"pixels": ("collaboard_pixels", "pixels"), "chat": ("chat", "messages")}
OUTPUT = threading.Lock()


def emit(kind, **items):
    with OUTPUT:
        print(json.dumps(dict(kind=kind, mono=time.perf_counter_ns(), utc=time.time_ns(), **items)), flush=True)


def document(service, value):
    if service == "pixels":
        return [int(value["x"]), int(value["y"]), value["color"], value["author"],
                value.get("r3Epoch"), value.get("r3Sequence"), str(value["_id"])]
    return [value["clientMessageId"], str(value["_id"])]


def changes(service, collection, run, stop):
    field = "author" if service == "pixels" else "clientMessageId"
    prefix = "^" + re.escape(run + "-")
    token = None
    pipeline = [{"$match": {"operationType": {"$in": ["insert", "update", "replace"]},
                            f"fullDocument.{field}": {"$regex": prefix}}}]
    try:
        with collection.watch(pipeline, full_document="updateLookup", max_await_time_ms=250,
                              batch_size=100) as stream:
            emit("ready", service=service)
            while not stop.is_set():
                event = stream.try_next()
                if event is not None:
                    token = stream.resume_token
                    emit("commit", service=service, value=document(service, event["fullDocument"]))
    except (PyMongoError, ValueError, KeyError) as error:
        # PyMongo reanuda los errores recuperables. Una interrupción restante invalida la cobertura temporal.
        emit("stream_error", service=service, category=type(error).__name__, had_resume_token=token is not None)


def hello(host, stop):
    # Sólo en D y sólo durante la ventana de elección, en paralelo por superviviente.
    with MongoClient(host, directConnection=True, serverSelectionTimeoutMS=100,
                     connectTimeoutMS=100, socketTimeoutMS=100) as client:
        while not stop.is_set():
            start = time.perf_counter_ns()
            try:
                reply = client.admin.command("hello")
                emit("hello", host=host, primary=reply.get("isWritablePrimary") is True,
                     set=reply.get("setName"), started=start)
            except PyMongoError:
                emit("hello_error", host=host, started=start)
            stop.wait(max(0, .075 - (time.perf_counter_ns() - start) / 1e9))


def reconcile(service, collection, board, operations):
    result = []
    for offset in range(0, len(operations), 200):
        batch = operations[offset:offset + 200]
        if service == "pixels":
            criteria = {"$or": [{"x": item["x"], "y": item["y"]} for item in batch]}
            fields = ("x", "y", "color", "author", "r3Epoch", "r3Sequence")
        else:
            criteria = {"boardId": board, "clientMessageId": {"$in": [item["message"] for item in batch]}}
            fields = ("clientMessageId",)
        for item in collection.find(criteria, projection={field: 1 for field in fields}, max_time_ms=3000):
            if (service == "pixels" and {"x", "y", "color", "author"} <= item.keys()
                    or service == "chat" and "clientMessageId" in item):
                result.append(document(service, item))
    return result


def legacy_reconcile(service, collection, board, operations, seconds):
    """A0 sólo revisita pendientes por clave en el drenaje posterior."""
    deadline = time.monotonic() + seconds
    results = []
    pending = operations
    while pending and time.monotonic() < deadline:
        current = reconcile(service, collection, board, pending)
        expected = {((item["x"], item["y"], item["color"], item["user"])
                     if service == "pixels" else item["message"]): item for item in pending}
        found = set()
        for value in current:
            identity = tuple(value[:4]) if service == "pixels" else value[0]
            if identity in expected:
                found.add(identity)
                results.append(value)
        pending = [item for identity, item in expected.items() if identity not in found]
        if pending:
            time.sleep(1)
    return results


def reintegration(client, host):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        try:
            status = client.admin.command("replSetGetStatus")
            primary = next((item for item in status["members"] if item["stateStr"] == "PRIMARY"), None)
            member = next((item for item in status["members"] if item["name"] == host), None)
            if primary and member and member["stateStr"] == "SECONDARY" and member["health"] == 1:
                lag = abs((primary["optimeDate"] - member["optimeDate"]).total_seconds())
                if lag < 1:
                    emit("reintegrated", host=host, optime_lag_s=lag)
                    return
        except PyMongoError:
            pass
        time.sleep(.25)
    emit("rejoin_error", host=host)


def main():
    config = json.loads(sys.stdin.readline())
    clients = {name: MongoClient(uri, serverSelectionTimeoutMS=1500, timeoutMS=4000)
               for name, uri in config["uris"].items()}
    stop = threading.Event()
    stop_hello = threading.Event()
    threads = []
    collections = {}
    try:
        for name, client in clients.items():
            expected = ("admin", "clusterMonitor") if name == "status" else (COLLECTIONS[name][0], "read")
            assigned = client.admin.command("connectionStatus")["authInfo"]["authenticatedUserRoles"]
            if {(role["db"], role["role"]) for role in assigned} != {expected}:
                raise ValueError("rol exclusivo de observación requerido")
        identity = clients["status"].admin.command("hello")
        version = clients["status"].admin.command("buildInfo")["version"]
        emit("identity", set=identity.get("setName"), version=version)
        for name in config["services"]:
            db, collection = COLLECTIONS[name]
            collections[name] = clients[name][db].get_collection(collection, read_concern=ReadConcern("majority"))
            if config["streaming"]:
                threads.append(threading.Thread(target=changes,
                                                args=(name, collections[name], config["run"], stop), daemon=True))
                threads[-1].start()
            else:
                clients[name][db].command("ping")
                emit("ready", service=name)
        for line in sys.stdin:
            item = json.loads(line)
            if item["op"] == "hello":
                for host in item["hosts"]:
                    threads.append(threading.Thread(target=hello, args=(host, stop_hello), daemon=True))
                    threads[-1].start()
            elif item["op"] == "stop_hello":
                stop_hello.set()
            elif item["op"] == "rejoin":
                reintegration(clients["status"], item["host"])
            elif item["op"] == "reconcile":
                values = {}
                for name, entries in item["operations"].items():
                    if item.get("legacy_seconds") and name == "pixels":
                        values[name] = legacy_reconcile(
                            name, collections[name], config["board"], entries, item["legacy_seconds"])
                    else:
                        values[name] = reconcile(name, collections[name], config["board"], entries)
                emit("final", label=item["label"], values=values)
            elif item["op"] == "stop":
                break
    except (PyMongoError, ValueError, KeyError) as error:
        emit("observer_error", category=type(error).__name__)
        return 1
    finally:
        stop.set()
        stop_hello.set()
        for worker in threads:
            worker.join(timeout=.5)
        for client in clients.values():
            client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
