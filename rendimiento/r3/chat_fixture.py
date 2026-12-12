#!/usr/bin/env python3
"""Prepara un tablero sintético y comprueba la autorización real de Chat por TLS."""
import argparse
import json
import os
from pathlib import Path
import ssl
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import uuid4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fixture(base, ca, folder):
    url = urlsplit(base)
    if url.scheme != "https" or url.hostname not in {"localhost", "127.0.0.1"} or url.path not in {"", "/"}:
        raise RuntimeError("usar el fixture TLS local")
    opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context(cafile=ca)))

    def request(method, path, expected, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        wire = json.dumps(body).encode() if body is not None else None
        try:
            with opener.open(Request(base.rstrip("/") + path, wire, headers, method=method), timeout=10) as response:
                status, value = response.status, response.read()
        except HTTPError as error:
            status, value = error.code, b""
        if status != expected:
            raise RuntimeError(f"{method} {path}: esperado {expected}, recibido {status}")
        return json.loads(value) if value else None

    def member(label):
        password = "R3-fixture-" + uuid4().hex + "!"
        return request("POST", "/api/auth/register", 201, {"name": "R3 " + label,
            "email": f"r3-{uuid4().hex}@example.com", "password": password,
            "confirm_password": password})["access_token"]

    owner = member("owner")
    outsider = member("outsider")
    board = request("POST", "/api/boards", 201, {"name": "R3 fixture"}, owner)["id"]
    route = f"/api/chat/boards/{board}/messages"
    request("GET", route, 200, token=owner)
    request("GET", route, 404, token=outsider)
    request("POST", route, 201, {"text": "R3 RBAC titular", "client_message_id": uuid4().hex}, owner)
    request("POST", route, 404, {"text": "R3 RBAC externo", "client_message_id": uuid4().hex}, outsider)
    if folder is not None:
        for name, value in (("fixture.token", owner), ("fixture.board", board)):
            with (folder / name).open("x", encoding="utf-8") as output:
                print(value, file=output)
    print("PASS RBAC Chat/PDP: titular autorizado y usuario externo sin acceso")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--out", type=Path, help="directorio privado nuevo para guardar el fixture del benchmark")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.out:
            args.out.mkdir(parents=True, mode=0o700, exist_ok=False)
        fixture(args.base, args.ca, args.out)
    except (OSError, KeyError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error) if type(error) is RuntimeError else type(error).__name__) from None
