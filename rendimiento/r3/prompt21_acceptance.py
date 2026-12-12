#!/usr/bin/env python3
"""Aceptación TLS y majority sin detener componentes del sandbox integrado."""
import argparse
import json
from pathlib import Path
import runpy
import ssl
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, Request, build_opener
from uuid import uuid4

from chat_fixture import NoRedirect, fixture


ROOT = Path.cwd()
MONGO = runpy.run_path(str(ROOT / "mongo/r3/prompt05-smoke.py"))


def acceptance(env_file, ca, directory):
    env = MONGO["read_env"](env_file)
    docker = MONGO["Docker"](None)
    sandbox = MONGO["Sandbox"](docker, env)
    sandbox.verify()
    roles = sandbox.roles()
    assert sorted(roles.values()) == ["PRIMARY", "SECONDARY", "SECONDARY"], roles
    print("PASS rs0", json.dumps(roles, sort_keys=True), flush=True)
    base = "https://localhost:18443"
    directory.mkdir(mode=0o700)
    fixture(base, ca, directory)
    token = (directory / "fixture.token").read_text().strip()
    board = (directory / "fixture.board").read_text().strip()
    opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context(cafile=str(ca))))

    def post(path, payload, status, bearer=False):
        headers = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + token
        try:
            with opener.open(Request(base + path, json.dumps(payload).encode(), headers), timeout=12) as response:
                assert response.status == status, (path, status, response.status)
                return json.loads(response.read())
        except HTTPError as error:
            if error.code != status:
                raise RuntimeError(f"{path} esperaba {status}, obtuvo {error.code}") from None
            return None

    route = f"/api/chat/boards/{board}/messages"
    message = uuid4().hex
    first = post(route, {"text": "R3 majority", "client_message_id": message}, 201, True)
    second = post(route, {"text": "R3 réplica descartada", "client_message_id": message}, 200, True)
    assert first == second, "Chat debe devolver la misma escritura"
    uri = MONGO["uri"](env, "CHAT_MONGO", "chat")
    chat_count = sandbox.mongo(f'''
const conn = new Mongo({json.dumps(uri)}).getDB("chat");
const answer = conn.runCommand({{find:"messages",
  filter:{{boardId:{json.dumps(board)},clientMessageId:{json.dumps(message)}}},
  projection:{{_id:0,text:1}}, readConcern:{{level:"majority"}},limit:2}});
if (!answer.ok) throw Error("majority");
return answer.cursor.firstBatch;
''')
    assert chat_count == [{"text": "R3 majority"}], "el mensaje idempotente debe persistir una sola vez"
    print("PASS Chat TLS, titular/externo, 201/200 idempotente y una escritura majority", flush=True)

    coordinate, other = sandbox.pick_coordinates(2)
    player = f"r3-acceptance-{uuid4().hex}"
    pixels = "/api/pixels/place"
    def place(point, color, identity, expected):
        return post(pixels, dict(x=point[0], y=point[1], color=color, user_id=identity), expected)

    place(coordinate, "#EF4444", player, 200)
    place(other, "#EF4444", player, 429)
    place(coordinate, "#0EA5E9", player + "-next", 200)
    result = {"x": coordinate[0], "y": coordinate[1], "color": "#0EA5E9"}
    MONGO["until"]("no se confirmó el pixel final con majority",
                   lambda: result in sandbox.colors([coordinate]), seconds=30)
    assert not sandbox.colors([other]), "el cooldown no deja persistir la segunda coordenada"
    print("PASS Pixels TLS, cooldown 429, FIFO en misma coordenada y color final majority", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("env", "ca", "fixture"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    acceptance(args.env, args.ca, args.fixture)
