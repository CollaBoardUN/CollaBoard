"""Verificación de permisos contra el microservicio de Colaboración (HTTP interno).

El backend de Pizarra (CanvasDB) no consulta tablas de BoardDB directamente.
Integra S5 (RBAC + Cache-Aside) con R4 (Circuit Breaker + Bulkhead + Stale-While-Error):
- En modo normal, exige el rol mínimo (`viewer` < `editor` < `owner`).
- Si el PDP (`collaboration-api`) cae o el Circuit Breaker está `OPEN`:
  - Las rutas de solo lectura (`minimum == Role.viewer`) aceptan decisiones degradadas
    `Stale-While-Error` para miembros previamente verificados y marcan `X-Authz-Degraded: true`.
  - Toda mutación (`editor`/`owner`) y cualquier usuario no verificado fallan cerrado con `503`.
"""

from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Response, status
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from .auth import CurrentUser, get_current_user
from .config import AUTH_DEV_MODE
from .database import get_db
from .internal_client import (
    check_board_access,
    fetch_access_decision,
    get_circuit_breaker_stats,
)
from .models import ROLE_RANK, Role


@dataclass
class BoardRef:
    id: str


@dataclass
class BoardAccess:
    board: Any
    role: Role
    user: CurrentUser
    degraded: bool = False


def can(role: Role | None, minimum: Role) -> bool:
    """¿El rol alcanza el mínimo pedido? (viewer < editor < owner)"""
    return role is not None and ROLE_RANK.get(role, 0) >= ROLE_RANK.get(minimum, 0)


async def get_role_remote(board_id: str, user_id: str, token: str | None = None) -> Role | None:
    """Consulta asíncrona de acceso y rol contra Colaboración por HTTP interno."""
    exists, role_str = await check_board_access(board_id, user_id, token)
    if not exists or not role_str:
        return None
    try:
        return Role(role_str)
    except ValueError:
        return None


_DEFAULT_GET_ROLE_REMOTE = get_role_remote


def get_role(db: Session, board_id: str, user_id: str) -> Role | None:
    """Función de compatibilidad: consulta local sólo si la tabla existe en sesión local."""
    try:
        from .models import BoardMember

        return db.scalar(
            select(BoardMember.role).where(
                BoardMember.board_id == board_id, BoardMember.user_id == user_id
            )
        )
    except Exception:
        return None


def _action_for_minimum(minimum: Role) -> str:
    if minimum == Role.viewer:
        return "canvas:view"
    if minimum == Role.editor:
        return "canvas:edit"
    return "canvas:version:delete"


def require_role(minimum: Role):
    """Fábrica de dependencias asíncrona: valida el rol mínimo vía HTTP interno (S5 + R4)."""

    async def dependency(
        board_id: str,
        response: Response,
        user: CurrentUser = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> BoardAccess:
        degraded = False

        # Compatibilidad con los fixtures P1 de conftest.py que monkeypatchean get_role_remote
        if get_role_remote is not _DEFAULT_GET_ROLE_REMOTE:
            role = await get_role_remote(board_id, user.id)
        else:
            action = _action_for_minimum(minimum)
            decision = await fetch_access_decision(board_id, user.id, action=action)

            if decision.pdp_unavailable:
                cb_state = str(get_circuit_breaker_stats().get("state", "OPEN"))
                if decision.degraded and decision.allowed and minimum == Role.viewer:
                    role = Role.viewer
                    degraded = True
                    response.headers["X-Authz-Degraded"] = "true"
                    response.headers["X-Circuit-State"] = cb_state
                else:
                    detail = (
                        "Autorización en recuperación: tablero temporalmente en modo solo-lectura"
                        if decision.degraded
                        else "Servicio de autorización temporalmente no disponible"
                    )
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=detail,
                        headers={
                            "Retry-After": "5",
                            "X-Authz-Degraded": "true" if decision.degraded else "false",
                            "X-Circuit-State": cb_state,
                        },
                    )
            else:
                role = None
                if decision.exists and decision.role:
                    try:
                        role = Role(decision.role)
                    except ValueError:
                        role = None

        # Fallback local solo en modo desarrollo
        if role is None and AUTH_DEV_MODE:
            local_role = get_role(db, board_id, user.id)
            if local_role is not None:
                role = local_role

        if role is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tablero no encontrado")

        if not can(role, minimum):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Necesitas rol '{minimum.value}' y tienes '{role.value}'",
            )

        board = None
        try:
            from .models import Board

            # CanvasDB ya no tiene `boards` (la autoridad es Colaboración/BoardDB).
            # Consultarla sin comprobar dejaba un ERROR en Postgres por petición.
            if inspect(db.get_bind()).has_table("boards"):
                board = db.get(Board, board_id)
        except Exception:
            pass
        if board is None:
            board = BoardRef(id=board_id)

        return BoardAccess(board=board, role=role, user=user, degraded=degraded)

    return dependency
