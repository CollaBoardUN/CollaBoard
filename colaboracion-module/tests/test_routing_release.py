"""P4 · P1: la conexión a la BD se libera antes de serializar la respuesta.

Si la sesión siguiera en transacción durante la serialización (que FastAPI hace en
otro turno del threadpool), una petición retendría su conexión mientras espera un
hilo: con carga sostenida, hilos y conexiones se bloquean entre sí.
"""

from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routing import ReleaseSessionRoute

seen: dict[str, bool] = {}


class Out(BaseModel):
    value: int

    @model_validator(mode="after")
    def record(self):
        # Se ejecuta durante la serialización de la respuesta.
        seen["en_transaccion_al_serializar"] = seen["session"].in_transaction()
        return self


def _app(route_class) -> FastAPI:
    router = APIRouter(route_class=route_class)

    @router.get("/x", response_model=Out)
    def endpoint(db: Session = Depends(get_db)):
        seen["session"] = db
        value = db.execute(text("SELECT 1")).scalar_one()
        assert db.in_transaction()
        return {"value": value}

    app = FastAPI()
    app.include_router(router)
    return app


def test_ruta_normal_retiene_la_conexion_al_serializar():
    from fastapi.routing import APIRoute

    seen.clear()
    with TestClient(_app(APIRoute)) as client:
        assert client.get("/x").json() == {"value": 1}
    assert seen["en_transaccion_al_serializar"] is True


def test_release_session_route_suelta_la_conexion_antes_de_serializar():
    seen.clear()
    with TestClient(_app(ReleaseSessionRoute)) as client:
        assert client.get("/x").json() == {"value": 1}
    assert seen["en_transaccion_al_serializar"] is False


def test_require_action_devuelve_la_conexion_antes_del_endpoint(client, ana, board):
    from app.auth import CurrentUser
    from app.database import SessionLocal
    from app.permissions import require_action
    from app.policy import Action

    dependency = require_action(Action.board_view)
    with SessionLocal() as db:
        access = dependency(board["id"], db=db, user=CurrentUser(id="ana", display_name="Ana"))
        # La conexión volvió al pool, pero el tablero sigue cargado y ligado a la sesión.
        assert not db.in_transaction()
        assert access.board in db
        assert access.board.name == "Tablero de Ana"
