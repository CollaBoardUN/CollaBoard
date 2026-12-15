"""Cuenta el trabajo por petición de collaboration-api: idas a board-db y saltos al threadpool.

El perfil de CPU (perfilar.py) muestra que la CPU de la réplica se va en el driver
de PostgreSQL, SQLAlchemy y el paso entre el bucle de eventos y el threadpool. Este
script mide esas cantidades por petición, de forma exacta y determinista:

  - consultas      sentencias SQL enviadas por psycopg;
  - ping_pre_ping  la sentencia vacía ";" con que pool_pre_ping valida la conexión;
  - BEGIN/COMMIT/ROLLBACK  comandos de transacción que salen de verdad a board-db;
  - checkouts      veces que la petición toma una conexión del pool;
  - conexiones     conexiones nuevas abiertas hacia board-db;
  - saltos         llamadas a anyio.to_thread.run_sync (cada dependencia o endpoint
                   síncrono de FastAPI es un salto al threadpool y de vuelta).

Corre DENTRO de la réplica (docker exec) con el TestClient de Starlette sobre la
misma app y la misma board-db; los contadores envuelven funciones solo en ese
proceso de Python, así que la réplica que atiende tráfico no cambia. Usa un usuario
y un tablero que ya existan (los crea el setup de k6 de P1).

Uso (desde la raíz del repo, con el banco de P1 levantado):
    python rendimiento/eficiencia/contar_consultas.py --etiqueta antes
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "load-balancer"))
import campana as lb  # noqa: E402

INNER = r'''
import json, time, os
from collections import Counter

import anyio.to_thread
import jwt
import psycopg
from sqlalchemy import event, select

C = Counter()

from psycopg._connection_base import BaseConnection

_exec = psycopg.Cursor.execute
def execute(self, query, *a, **k):
    # El ping de pool_pre_ping de SQLAlchemy con psycopg es la sentencia vacía ";".
    C["ping_pre_ping" if str(query).strip() == ";" else "consultas"] += 1
    return _exec(self, query, *a, **k)
psycopg.Cursor.execute = execute

# BEGIN / COMMIT / ROLLBACK que psycopg envía de verdad (un ROLLBACK sin transacción
# abierta no sale a la red y no pasa por aquí).
_cmd = BaseConnection._exec_command
def exec_command(self, command, *a, **k):
    text = command.decode() if isinstance(command, bytes) else str(command)
    C[text.split()[0].upper()] += 1
    return _cmd(self, command, *a, **k)
BaseConnection._exec_command = exec_command

_run_sync = anyio.to_thread.run_sync
async def run_sync(*a, **k):
    C["saltos_threadpool"] += 1
    return await _run_sync(*a, **k)
anyio.to_thread.run_sync = run_sync

from app.database import engine, SessionLocal
from app.models import BoardMember
from app.main import app
from starlette.testclient import TestClient

event.listen(engine, "checkout", lambda *a: C.update(["checkouts"]))
event.listen(engine, "connect", lambda *a: C.update(["conexiones_nuevas"]))

with SessionLocal() as db:
    m = db.execute(select(BoardMember).order_by(BoardMember.id).limit(1)).scalar_one()
    user_id, board_id = m.user_id, m.board_id

token = jwt.encode(
    {"sub": user_id, "name": "conteo", "iss": "collaboard-auth", "exp": int(time.time()) + 600},
    os.environ["JWT_SECRET"], algorithm="HS256",
)
client = TestClient(app)  # sin `with`: no arranca el lifespan (outbox) del proceso de prueba
h = {"Authorization": f"Bearer {token}"}
rutas = {"GET /api/boards": "/boards", "GET /api/boards/{id}": f"/boards/{board_id}"}

N = 50
out = {}
for nombre, ruta in rutas.items():
    for _ in range(5):  # calentamiento: conexiones del pool y caché de sentencias
        assert client.get(ruta, headers=h).status_code == 200
    C.clear()
    t0 = time.process_time()
    for _ in range(N):
        r = client.get(ruta, headers=h)
        assert r.status_code == 200, r.text
    cpu_ms = (time.process_time() - t0) * 1000 / N
    out[nombre] = {k: round(v / N, 2) for k, v in sorted(C.items())}
    idas = C["consultas"] + C["ping_pre_ping"] + C["BEGIN"] + C["COMMIT"] + C["ROLLBACK"]
    out[nombre]["idas_a_board_db"] = round(idas / N, 2)
    # CPU del proceso de prueba por petición (incluye el TestClient): solo orientativa.
    out[nombre]["cpu_ms_proceso_prueba"] = round(cpu_ms, 2)
print(json.dumps(out))
'''


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--etiqueta", required=True)
    args = ap.parse_args()

    replica = lb.containers(lb.SERVICE)[0]
    res = subprocess.run(
        ["docker", "exec", "-i", "-w", "/app", replica, "python", "-"],
        input=INNER, text=True, encoding="utf-8", capture_output=True, check=False,
    )
    if res.returncode != 0:
        print(res.stdout, res.stderr, file=sys.stderr)
        return 1
    data = json.loads(res.stdout.strip().splitlines()[-1])
    out_dir = HERE / "resultados" / "perfil" / args.etiqueta
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "consultas.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
