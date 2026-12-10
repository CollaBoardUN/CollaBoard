"""Interoperabilidad de la Pizarra con el estándar abierto JSON Canvas 1.0 (P4 · I1).

GET  /boards/{id}/export   descarga el tablero como `.canvas`      (viewer+, canvas:view)
POST /boards/{id}/import   reemplaza el tablero por un `.canvas`   (editor+, canvas:edit)
GET  /interop/openapi.json contrato OpenAPI 3.1 público de estas rutas

En el gateway se publican como /api/canvas/boards/{id}/export, /api/canvas/boards/{id}/import
y /api/canvas/openapi.json. El control de acceso es el mismo PEP de S5 (`require_role`, que
consulta al PDP de Colaboración): exportar es leer el lienzo e importar es editarlo.
"""

import json
import re
from functools import lru_cache
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..adapters.json_canvas import (
    FILE_EXTENSION,
    MEDIA_TYPE,
    SPEC_VERSION,
    CanvasImportError,
    JsonCanvasDocument,
    from_json_canvas,
    to_json_canvas,
)
from ..models import Role
from ..permissions import BoardAccess, require_role
from ..persistence import service
from ..persistence.schemas import VersionOut
from ..persistence.store import BoardGone, TooManyVersions

router = APIRouter(prefix="/boards/{board_id}", tags=["Interoperabilidad"])
contract_router = APIRouter(tags=["Interoperabilidad"])

PUBLIC_PREFIX = "/api/canvas"
SPEC_URL = "https://jsoncanvas.org/spec/1.0/"
JSON = "application/json"
_DOCUMENT_REF = {"$ref": "#/components/schemas/JsonCanvasDocument"}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_-]")


class ImportOut(BaseModel):
    board_id: str
    format: Literal["jsoncanvas"] = "jsoncanvas"
    spec_version: str = SPEC_VERSION
    nodes: int
    edges: int
    elements: int
    seq: int
    version: VersionOut | None
    backup: VersionOut | None


def negotiate(accept: str | None) -> str | None:
    """Elige el tipo de la respuesta según `Accept` (RFC 9110 §12.5.1).

    `application/vnd.jsoncanvas+json` es el tipo propio del formato y `application/json`
    sirve a clientes REST genéricos. Sin `Accept`, o con comodines, se responde el tipo
    propio. None = ningún tipo aceptable (406).
    """
    if not accept or not accept.strip():
        return MEDIA_TYPE
    best, best_q = None, 0.0
    for part in accept.split(","):
        media, *params = (p.strip() for p in part.split(";"))
        q = 1.0
        for param in params:
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    q = float(value)
                except ValueError:
                    q = 0.0
        media = media.lower()
        if media in (MEDIA_TYPE, JSON):
            candidate = media
        elif media in ("*/*", "application/*"):
            candidate = MEDIA_TYPE
        else:
            continue
        if q > best_q:
            best, best_q = candidate, q
    return best


def _require_canvas_body(request: Request) -> None:
    """Importar solo acepta JSON: el tipo propio del formato o `application/json`."""
    media = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if media not in (MEDIA_TYPE, JSON):
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Envía el documento con Content-Type {MEDIA_TYPE} o {JSON}",
        )


_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Sin token o token inválido"},
    403: {"description": "El rol no alcanza para la acción (RBAC de S5)"},
    404: {"description": "El tablero no existe o no eres miembro"},
}


@router.get(
    "/export",
    summary="Exportar el tablero en JSON Canvas 1.0",
    response_class=Response,
    responses={
        200: {
            "description": "Documento JSON Canvas 1.0 (archivo `.canvas`)",
            "content": {MEDIA_TYPE: {"schema": _DOCUMENT_REF}, JSON: {"schema": _DOCUMENT_REF}},
        },
        406: {"description": "`Accept` no admite ninguno de los dos tipos"},
        **_ERRORS,
    },
)
async def export_board(
    request: Request,
    response: Response,
    format: Literal["jsoncanvas"] = Query(default="jsoncanvas", description="Formato abierto"),
    extensions: bool = Query(
        default=True,
        description="Incluir la extensión `collaboard` (sin ella el documento es estándar puro)",
    ),
    access: BoardAccess = Depends(require_role(Role.viewer)),
) -> Response:
    media = negotiate(request.headers.get("accept"))
    if media is None:
        raise HTTPException(
            status.HTTP_406_NOT_ACCEPTABLE, f"Tipos disponibles: {MEDIA_TYPE}, {JSON}"
        )
    elements, seq, _ = await service.current_state(access.board.id)
    document = to_json_canvas(elements, include_extension=extensions)
    filename = f"board-{_SAFE_NAME.sub('', access.board.id)}{FILE_EXTENSION}"
    exported = Response(
        content=json.dumps(document, ensure_ascii=False, indent=2),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Link": f'<{SPEC_URL}>; rel="describedby"',
            "Cache-Control": "no-store",
            "Vary": "Accept",
            "X-Canvas-Seq": str(seq),
        },
    )
    # El PEP escribe sus cabeceras en la respuesta compartida de FastAPI (R4: X-Authz-Degraded
    # y X-Circuit-State en modo solo lectura). Al devolver una Response propia hay que copiarlas
    # o el cliente no sabría que la decisión vino de la caché degradada.
    for name, value in response.headers.items():
        if name.lower() not in ("content-length", "content-type") and name not in exported.headers:
            exported.headers[name] = value
    return exported


@router.post(
    "/import",
    summary="Importar un documento JSON Canvas 1.0 (reemplaza el tablero)",
    response_model=ImportOut,
    dependencies=[Depends(_require_canvas_body)],
    responses={
        409: {"description": "El tablero llegó al máximo de versiones guardadas"},
        415: {"description": "Content-Type distinto de JSON Canvas o JSON"},
        422: {"description": "El documento no cumple JSON Canvas 1.0 o los límites del tablero"},
        **_ERRORS,
    },
    openapi_extra={"requestBody": {"content": {JSON: {"schema": _DOCUMENT_REF}}}},
)
async def import_board(
    document: JsonCanvasDocument = Body(media_type=MEDIA_TYPE),
    access: BoardAccess = Depends(require_role(Role.editor)),
) -> ImportOut:
    try:
        elements = from_json_canvas(document, access.user.id)
    except CanvasImportError as exc:
        raise HTTPException(422, exc.errors) from None
    try:
        version, backup, seq = await service.import_state(access.board.id, elements, access.user)
    except TooManyVersions:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Llegaste al máximo de versiones guardadas. Borra alguna para importar.",
        ) from None
    except BoardGone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tablero no encontrado") from None
    return ImportOut(
        board_id=access.board.id,
        nodes=len(document.nodes),
        edges=len(document.edges),
        elements=len(elements),
        seq=seq,
        version=version,
        backup=backup,
    )


@lru_cache(maxsize=1)
def public_contract() -> dict[str, Any]:
    """Contrato OpenAPI 3.1 de las rutas de interoperabilidad, con las rutas públicas del gateway.

    Solo describe estas rutas: las internas del servicio no se publican (S2).
    """
    spec = get_openapi(
        title="CollaBoard · Interoperabilidad de la Pizarra",
        version="1.0.0",
        openapi_version="3.1.0",
        summary="Exportar e importar tableros en el estándar abierto JSON Canvas 1.0",
        description=(
            "Contrato público de interoperabilidad. Autenticación con el JWT de CollaBoard "
            "(`Authorization: Bearer`). Exportar exige el rol viewer (acción `canvas:view`) e "
            f"importar el rol editor (acción `canvas:edit`). Especificación del formato: {SPEC_URL}"
        ),
        routes=router.routes,
        servers=[{"url": "/", "description": "Mismo origen, detrás de reverse-proxy y gateway"}],
    )
    spec["paths"] = {PUBLIC_PREFIX + path: item for path, item in spec["paths"].items()}
    spec["externalDocs"] = {"description": "JSON Canvas 1.0", "url": SPEC_URL}
    return spec


@contract_router.get("/interop/openapi.json", include_in_schema=False)
def interop_contract() -> JSONResponse:
    return JSONResponse(public_contract())
