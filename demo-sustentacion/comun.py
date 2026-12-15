"""Utilidades compartidas por los scripts de la demostración (P1 y R1).

Todo corre contra una pila propia de Docker Compose, el proyecto `p4r1demo`, con
volúmenes nuevos: no toca la pila de desarrollo ni los datos del equipo.
Solo usa la biblioteca estándar de Python.
"""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
RESULTADOS = HERE / "resultados"
PROYECTO = "p4r1demo"
BASE = "https://localhost:8443"
CA = ROOT / "gateway" / "certs" / "ca.crt"

# Pila completa + balanceador (P1) + réplica síncrona (R1) + lecturas en el standby.
COMPOSE = [
    "docker", "compose", "-p", PROYECTO, "--env-file", ".env.example",
    "-f", "docker-compose.yml",
    "-f", "notifications-module/compose.gateway.yml",
    "-f", "rendimiento/load-balancer/compose.override.yml",
    "-f", "r1/compose.replication.yml",
    "-f", "docker-compose.read-replicas.yml",
    "-f", "demo-sustentacion/compose.demo.yml",
]
PRIMARIO = f"{PROYECTO}-board-db-1"
STANDBY = f"{PROYECTO}-board-db-replica-1"

NEGRITA, VERDE, ROJO, GRIS, FIN = "\033[1m", "\033[32m", "\033[31m", "\033[90m", "\033[0m"


def preparar_consola() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if os.name == "nt":
        os.system("")  # activa los códigos de color ANSI en la consola de Windows


def sh(args: list[str], *, check: bool = True, timeout: float | None = None) -> str:
    r = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"falló: {' '.join(args)}\n{r.stdout}{r.stderr}")
    return (r.stdout or "").strip()


def compose(*args: str, timeout: float | None = 900) -> str:
    return sh([*COMPOSE, *args], timeout=timeout)


def psql(contenedor: str, consulta: str, *, check: bool = False) -> str:
    return sh(["docker", "exec", contenedor, "sh", "-c",
               f'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "{consulta}"'], check=check)


def corriendo(contenedor: str) -> bool:
    return sh(["docker", "inspect", "-f", "{{.State.Running}}", contenedor], check=False) == "true"


def contenedores(servicio: str) -> list[str]:
    salida = sh(["docker", "ps", "--filter", f"label=com.docker.compose.project={PROYECTO}",
                 "--filter", f"label=com.docker.compose.service={servicio}",
                 "--format", "{{.Names}}"], check=False)
    return sorted(salida.split())


def log(msg: str) -> None:
    print(f"{GRIS}[{time.strftime('%H:%M:%S')}]{FIN} {msg}", flush=True)


def titulo(texto: str) -> None:
    linea = "═" * 78
    print(f"\n{NEGRITA}{linea}\n  {texto}\n{linea}{FIN}")


def escenario(partes: list[tuple[str, str]]) -> None:
    ancho = max(len(k) for k, _ in partes)
    for k, v in partes:
        print(f"  {NEGRITA}{k.ljust(ancho)}{FIN}  {v}")


def pausa(activa: bool, texto: str = "Enter para continuar") -> None:
    if activa:
        try:
            input(f"\n{GRIS}▶ {texto}…{FIN}")
        except EOFError:
            pass


def tabla(cabecera: list[str], filas: list[list[str]]) -> None:
    anchos = [max(len(str(x)) for x in col) for col in zip(cabecera, *filas)]
    sep = "─┼─".join("─" * a for a in anchos)
    print("  " + " │ ".join(str(c).ljust(a) for c, a in zip(cabecera, anchos)))
    print("  " + sep)
    for f in filas:
        print("  " + " │ ".join(str(c).ljust(a) for c, a in zip(f, anchos)))


_CTX = ssl.create_default_context(cafile=str(CA)) if CA.exists() else None


def http(metodo: str, ruta: str, token: str | None = None, cuerpo: dict | None = None,
         timeout: float = 5) -> tuple[int, dict | list | None]:
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    cab = {"Content-Type": "application/json"} if datos else {}
    if token:
        cab["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + ruta, data=datos, headers=cab, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw) if raw else None
            except ValueError:
                return r.status, None
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:  # noqa: BLE001 - caída o timeout: se cuenta como fallo (código 0)
        return 0, None


def usuario_demo() -> str:
    """Registra un usuario descartable y devuelve su JWT."""
    clave = "Demo-P4-" + uuid.uuid4().hex[:10] + "!x"
    cuerpo = {"name": "Demo P4", "email": f"demo-{uuid.uuid4().hex[:8]}@collaboard.test",
              "password": clave, "confirm_password": clave}
    codigo, datos = http("POST", "/api/auth/register", cuerpo=cuerpo, timeout=10)
    if codigo not in (200, 201) or not isinstance(datos, dict) or "access_token" not in datos:
        raise RuntimeError(f"no se pudo registrar el usuario de la demo (HTTP {codigo}). "
                           "¿Corrió preparar.py?")
    return datos["access_token"]
