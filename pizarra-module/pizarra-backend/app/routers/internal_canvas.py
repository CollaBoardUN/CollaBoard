"""Router de endpoints internos para CanvasDB y telemetría de resiliencia (R4).

DELETE /internal/canvas/boards/{board_id}
Purga el canvas y versiones de forma idempotente y bloquea autosaves tardíos.

GET /internal/canvas/circuit-breaker
Expone el estado en tiempo real del Circuit Breaker, Bulkhead y caché del PEP de Pizarra
protegido con `X-Service-Token`.
"""

import hmac
import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.orm import Session

from ..config import INTERNAL_SERVICE_TOKEN
from ..database import get_db
from ..internal_client import (
    get_access_cache_stats,
    get_circuit_breaker_stats,
    invalidate_access_cache,
)
from ..persistence.autosave import autosaver
from ..persistence.store import purge_board

log = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/canvas", tags=["Canvas Interno"])


def _verify_service_token(
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
) -> None:
    if not INTERNAL_SERVICE_TOKEN or not x_service_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credencial de servicio inválida o ausente",
        )
    if not hmac.compare_digest(
        x_service_token.encode("utf-8"), INTERNAL_SERVICE_TOKEN.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credencial de servicio inválida o ausente",
        )


@router.get("/circuit-breaker")
def read_circuit_breaker_status(
    _: None = Depends(_verify_service_token),
) -> dict[str, Any]:
    """Devuelve la telemetría del Circuit Breaker, Bulkhead y caché del PEP de Pizarra."""
    return {
        **get_circuit_breaker_stats(),
        "cache": get_access_cache_stats(),
    }


@router.delete("/boards/{board_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_canvas_board(board_id: str, db: Session = Depends(get_db)) -> Response:
    """Purga de forma idempotente el estado del canvas y sus versiones en CanvasDB.

    - Bloquea inmediatamente cualquier autosave tardío para evitar resucitar el tablero.
    - Elimina filas de board_states y board_versions en CanvasDB.
    - Registra la purga en purged_boards para persistir el bloqueo.
    - Retorna 204 No Content.
    """
    # 1. Invalidar caché del PEP y cancelar tareas pendientes de autosave
    invalidate_access_cache(board_id)
    autosaver.mark_purged(board_id)

    # 2. Purga y registro persistente en CanvasDB
    purge_board(db, board_id)
    log.info("Canvas del tablero %s purgado exitosamente de CanvasDB", board_id)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
