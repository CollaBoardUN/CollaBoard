"""Rutas que devuelven la conexión a la BD al terminar el endpoint (P4 · P1, ADR 0022).

Los endpoints son síncronos: FastAPI los ejecuta en el threadpool de AnyIO y, al
volver, valida y serializa la respuesta en OTRO turno del threadpool. La sesión de
`get_db` se cerraba recién después de esa serialización, así que una petición podía
retener su conexión mientras esperaba un hilo libre. Con carga sostenida se cerraba
el ciclo: todas las conexiones retenidas por peticiones que esperaban hilo y todos
los hilos ocupados por peticiones que esperaban conexión (`idle in transaction`,
réplica al 0 % de CPU hasta que el pool_timeout las cortaba con 500).

`ReleaseSessionRoute` cierra las sesiones del endpoint en el mismo hilo, apenas
termina. Así una conexión solo la retiene un hilo que está trabajando y, como el
threadpool es más pequeño que el pool (APP_THREADPOOL_TOKENS), ningún hilo espera
una conexión. `Session.close()` conserva el estado ya cargado de los objetos que se
serializan después; cerrar dos veces (aquí y en `get_db`) no tiene efecto.
"""

import functools
import inspect
from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute
from sqlalchemy.orm import Session


def _release_sessions_after(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(endpoint)  # conserva la firma: FastAPI resuelve las dependencias igual
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return endpoint(*args, **kwargs)
        finally:
            for value in (*args, *kwargs.values()):
                if isinstance(value, Session):
                    value.close()

    return wrapper


class ReleaseSessionRoute(APIRoute):
    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        if not inspect.iscoroutinefunction(endpoint):
            endpoint = _release_sessions_after(endpoint)
        super().__init__(path, endpoint, **kwargs)
