"""Adaptador entre el lienzo de CollaBoard y el estándar abierto JSON Canvas 1.0 (P4 · I1).

Patrón Adapter con formato canónico abierto: la Pizarra sigue trabajando con sus
`CanvasElement` internos (los mismos del WebSocket y de CanvasDB) y solo este módulo
conoce JSON Canvas (https://jsoncanvas.org/spec/1.0/).

Exportar (`to_json_canvas`):
  - Cada elemento es un nodo `text` con su caja envolvente en enteros, como pide el
    estándar. Las notas y las figuras con texto llevan ese texto; el resto, texto vacío.
  - Una flecha o línea recta cuyos dos extremos caen en el punto medio de un lado de dos
    nodos es un conector: se exporta como arista (`edges[]`, con `fromSide`/`toSide`).
  - Lo que el estándar no expresa (tipo de figura, trazo, puntos, coordenadas con
    decimales) viaja en la propiedad `collaboard` de cada nodo o arista. Las
    herramientas que no la conocen la ignoran; CollaBoard la usa para que
    exportar -> importar -> exportar devuelva el mismo documento.

Importar (`from_json_canvas`):
  - Con la extensión se reconstruye el elemento original. Si otra herramienta movió,
    redimensionó, recoloreó o cambió el texto del nodo, manda lo que dice el estándar.
  - Sin la extensión (archivo de otra herramienta): `text`/`link`/`file` -> nota
    (`sticky`), `group` -> rectángulo con su etiqueta y cada arista -> flecha o línea
    entre los lados de sus nodos.
  - Todo pasa por `clean_element`, la misma validación de los elementos que llegan por
    WebSocket. Lo que no cumple el estándar o los límites se rechaza (422); nunca se
    recorta en silencio.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from ..realtime.validation import MAX_ELEMENTS, MAX_ID, MAX_TEXT, clean_element

SPEC_VERSION = "1.0"
MEDIA_TYPE = "application/vnd.jsoncanvas+json"
FILE_EXTENSION = ".canvas"
EXTENSION_KEY = "collaboard"
EXTENSION_VERSION = 1

# Los colores predefinidos "1".."6" no tienen un valor fijo en la especificación; se usan
# los de Obsidian Canvas, la herramienta de referencia del formato.
PRESET_COLORS = {
    "1": "#FB464C",  # rojo
    "2": "#E9973F",  # naranja
    "3": "#E0DE71",  # amarillo
    "4": "#44CF6E",  # verde
    "5": "#53DFDD",  # cian
    "6": "#A882FF",  # morado
}
DEFAULT_STROKE = "#111827"
DEFAULT_NOTE_FILL = "#FEF08A"  # el mismo amarillo de las notas creadas en la Pizarra
DEFAULT_GROUP_STROKE = "#64748B"

POINT_TYPES = {"pencil", "line", "arrow"}
CENTERED_TYPES = {"circle", "triangle", "star"}
CONNECTOR_TYPES = {"line", "arrow"}
SIDES = ("top", "right", "bottom", "left")
_EPS = 1e-6


# ----------------------------------------------------------------- modelo del estándar


def _json_integer(value: Any) -> Any:
    """El estándar define x, y, width y height como enteros: acepta 10 y 10.0, no "10" ni 10.5."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("debe ser un número entero")
    if isinstance(value, float) and not (math.isfinite(value) and value.is_integer()):
        raise ValueError("debe ser un número entero")
    return int(value)


Integer = Annotated[int, BeforeValidator(_json_integer)]
Size = Annotated[int, BeforeValidator(_json_integer), Field(gt=0)]
NodeId = Annotated[str, Field(min_length=1, max_length=MAX_ID)]
CanvasColor = Annotated[
    str,
    Field(
        pattern=r"^(#[0-9A-Fa-f]{6}|#[0-9A-Fa-f]{3}|[1-6])$",
        description='Color hexadecimal ("#FF0000") o uno de los predefinidos "1" a "6".',
    ),
]
Side = Literal["top", "right", "bottom", "left"]
End = Literal["none", "arrow"]
Extension = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Extensión opcional de CollaBoard (tipo de figura, trazo y geometría exacta). "
            "Las herramientas que no la conocen la ignoran."
        )
    ),
]


class _CanvasModel(BaseModel):
    # Las propiedades desconocidas de otras herramientas se ignoran (no son error).
    model_config = ConfigDict(extra="ignore")


class _Node(_CanvasModel):
    id: NodeId
    x: Integer
    y: Integer
    width: Size
    height: Size
    color: CanvasColor | None = None
    collaboard: Extension = None


class JsonCanvasTextNode(_Node):
    type: Literal["text"]
    text: str = Field(max_length=MAX_TEXT, description="Texto plano con sintaxis Markdown.")


class JsonCanvasFileNode(_Node):
    type: Literal["file"]
    file: str = Field(min_length=1, max_length=MAX_TEXT)
    subpath: str | None = Field(default=None, pattern=r"^#", max_length=MAX_TEXT)


class JsonCanvasLinkNode(_Node):
    type: Literal["link"]
    url: str = Field(min_length=1, max_length=MAX_TEXT)


class JsonCanvasGroupNode(_Node):
    type: Literal["group"]
    label: str | None = Field(default=None, max_length=MAX_TEXT)
    background: str | None = None
    backgroundStyle: Literal["cover", "ratio", "repeat"] | None = None


JsonCanvasNode = Annotated[
    JsonCanvasTextNode | JsonCanvasFileNode | JsonCanvasLinkNode | JsonCanvasGroupNode,
    Field(discriminator="type"),
]


class JsonCanvasEdge(_CanvasModel):
    id: NodeId
    fromNode: NodeId
    fromSide: Side | None = None
    fromEnd: End | None = None
    toNode: NodeId
    toSide: Side | None = None
    toEnd: End | None = None
    color: CanvasColor | None = None
    label: str | None = Field(default=None, max_length=MAX_TEXT)
    collaboard: Extension = None


class JsonCanvasDocument(_CanvasModel):
    """Documento JSON Canvas 1.0 (archivo `.canvas`)."""

    nodes: list[JsonCanvasNode] = Field(default_factory=list, max_length=MAX_ELEMENTS)
    edges: list[JsonCanvasEdge] = Field(default_factory=list, max_length=MAX_ELEMENTS)


class CanvasImportError(Exception):
    """Documento válido para el esquema pero imposible de convertir (ids, referencias, límites)."""

    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__(f"{len(errors)} error(es) en el documento JSON Canvas")
        self.errors = errors


# ----------------------------------------------------------------- geometría


def _round(value: float) -> int:
    return math.floor(value + 0.5)


def element_bounds(element: dict) -> tuple[float, float, float, float]:
    """Caja envolvente visible de un elemento (igual que `getElementBounds` del frontend)."""
    x, y = element["x"], element["y"]
    width, height = element["width"], element["height"]
    kind = element["type"]
    if kind in CENTERED_TYPES:
        diameter = max(width, height)
        return x + width / 2 - diameter / 2, y + height / 2 - diameter / 2, diameter, diameter
    if kind not in POINT_TYPES:
        return x, y, width, height
    points = element.get("points") or [0, 0]
    xs, ys = points[0::2], points[1::2]
    min_x, min_y = min(xs), min(ys)
    return x + min_x, y + min_y, max(max(xs) - min_x, 1), max(max(ys) - min_y, 1)


def _node_box(element: dict) -> tuple[int, int, int, int]:
    x, y, width, height = element_bounds(element)
    return _round(x), _round(y), max(1, _round(width)), max(1, _round(height))


def _anchors(box: tuple[float, float, float, float]) -> dict[str, tuple[float, float]]:
    """Punto medio de cada lado: donde JSON Canvas ancla las aristas (`fromSide`/`toSide`)."""
    x, y, width, height = box
    return {
        "top": (x + width / 2, y),
        "right": (x + width, y + height / 2),
        "bottom": (x + width / 2, y + height),
        "left": (x, y + height / 2),
    }


def _facing_side(box: tuple[float, ...], other: tuple[float, ...]) -> str:
    """Lado de `box` que mira hacia `other` (cuando la arista no indica el lado)."""
    dx = (other[0] + other[2] / 2) - (box[0] + box[2] / 2)
    dy = (other[1] + other[3] / 2) - (box[1] + box[3] / 2)
    if abs(dx) >= abs(dy):
        return "right" if dx >= 0 else "left"
    return "bottom" if dy >= 0 else "top"


def _connector_ends(element: dict) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Extremos absolutos de una flecha o línea recta (4 números en `points`)."""
    if element.get("type") not in CONNECTOR_TYPES:
        return None
    points = element.get("points")
    if not isinstance(points, list) or len(points) != 4:
        return None
    x, y = element["x"], element["y"]
    return (x + points[0], y + points[1]), (x + points[2], y + points[3])


def _same_point(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return abs(a[0] - b[0]) <= _EPS and abs(a[1] - b[1]) <= _EPS


# ----------------------------------------------------------------- colores


def _is_hex6(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 7
        and value[0] == "#"
        and all(c in "0123456789abcdefABCDEF" for c in value[1:])
    )


def _to_hex(color: str | None) -> str | None:
    """Color de JSON Canvas -> hexadecimal de 6 dígitos de la Pizarra."""
    if color is None:
        return None
    if color in PRESET_COLORS:
        return PRESET_COLORS[color]
    if len(color) == 4:  # #RGB
        return "#" + "".join(c * 2 for c in color[1:])
    return color


def _same_color(a: str | None, b: str | None) -> bool:
    return (a or "").lower() == (b or "").lower()


def _node_color(element: dict) -> str | None:
    """Notas: su relleno. Figuras, trazos y conectores: el color del trazo."""
    fill, stroke = element.get("fillColor"), element.get("strokeColor")
    if element["type"] == "sticky":
        return fill if _is_hex6(fill) else None
    if _is_hex6(stroke):
        return stroke
    return fill if _is_hex6(fill) else None


def _set_node_color(element: dict, color: str) -> None:
    """Inverso de `_node_color`: escribe el color en el mismo campo del que se lee."""
    if element["type"] == "sticky":
        element["fillColor"] = color
    elif _is_hex6(element.get("strokeColor")) or not _is_hex6(element.get("fillColor")):
        element["strokeColor"] = color
    else:
        element["fillColor"] = color


# ----------------------------------------------------------------- exportar


def _extension(element: dict) -> dict:
    # authorId no sale del sistema: es un identificador interno de usuario.
    return {
        "v": EXTENSION_VERSION,
        "element": {k: v for k, v in element.items() if k != "authorId"},
    }


def _to_node(element: dict, include_extension: bool) -> dict:
    x, y, width, height = _node_box(element)
    node: dict[str, Any] = {
        "id": element["id"],
        "type": "text",
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "text": element.get("text") or "",
    }
    color = _node_color(element)
    if color:
        node["color"] = color
    if include_extension:
        node[EXTENSION_KEY] = _extension(element)
    return node


def _to_edge(
    element: dict, start: tuple[str, str], end: tuple[str, str], include_extension: bool
) -> dict:
    edge: dict[str, Any] = {
        "id": element["id"],
        "fromNode": start[0],
        "fromSide": start[1],
        "fromEnd": "none",
        "toNode": end[0],
        "toSide": end[1],
        "toEnd": "arrow" if element["type"] == "arrow" else "none",
    }
    if _is_hex6(element.get("strokeColor")):
        edge["color"] = element["strokeColor"]
    if element.get("text"):
        edge["label"] = element["text"]
    if include_extension:
        edge[EXTENSION_KEY] = _extension(element)
    return edge


def to_json_canvas(elements: list[dict], *, include_extension: bool = True) -> dict:
    """Elementos del tablero (en orden de dibujo) -> documento JSON Canvas 1.0.

    El orden se conserva: en JSON Canvas el primer nodo queda al fondo, igual que en la Pizarra.
    """
    anchors: list[tuple[str, dict[str, tuple[float, float]]]] = [
        (e["id"], _anchors(_node_box(e))) for e in elements if _connector_ends(e) is None
    ]

    def attached_to(point: tuple[float, float]) -> tuple[str, str] | None:
        for node_id, sides in anchors:
            for side in SIDES:
                if _same_point(point, sides[side]):
                    return node_id, side
        return None

    edges: list[dict] = []
    edge_ids: set[str] = set()
    for element in elements:
        ends = _connector_ends(element)
        if ends is None:
            continue
        start, end = attached_to(ends[0]), attached_to(ends[1])
        if start and end:
            edges.append(_to_edge(element, start, end, include_extension))
            edge_ids.add(element["id"])

    nodes = [_to_node(e, include_extension) for e in elements if e["id"] not in edge_ids]
    return {"nodes": nodes, "edges": edges}


# ----------------------------------------------------------------- importar


def _extension_element(extension: dict | None) -> dict | None:
    if (
        isinstance(extension, dict)
        and extension.get("v") == EXTENSION_VERSION
        and isinstance(extension.get("element"), dict)
    ):
        return dict(extension["element"])
    return None


def _standard_element(node: _Node) -> dict:
    """Nodo de otra herramienta (sin extensión) -> elemento equivalente de la Pizarra."""
    color = _to_hex(node.color)
    element: dict[str, Any] = {
        "id": node.id,
        "x": node.x,
        "y": node.y,
        "width": node.width,
        "height": node.height,
    }
    if isinstance(node, JsonCanvasGroupNode):
        element.update(
            type="rectangle",
            fillColor="transparent",
            strokeColor=color or DEFAULT_GROUP_STROKE,
            strokeWidth=2,
        )
        text = node.label or ""
    else:
        element.update(
            type="sticky",
            fillColor=color or DEFAULT_NOTE_FILL,
            strokeColor=DEFAULT_STROKE,
            strokeWidth=1,
        )
        if isinstance(node, JsonCanvasTextNode):
            text = node.text
        elif isinstance(node, JsonCanvasLinkNode):
            text = node.url
        else:
            text = node.file + (node.subpath or "")
    if text:
        element["text"] = text
    return element


def _move_or_fit(element: dict, node: _Node) -> dict:
    """Aplica al elemento la caja que trae el nodo (otra herramienta lo movió o redimensionó).

    Solo cambia lo que cambió: si el tamaño entero coincide, conserva el tamaño exacto
    (con decimales) y solo traslada.
    """
    bx, by, bw, bh = element_bounds(element)
    tx = bx if node.x == _round(bx) else float(node.x)
    ty = by if node.y == _round(by) else float(node.y)
    tw = bw if node.width == max(1, _round(bw)) else float(node.width)
    th = bh if node.height == max(1, _round(bh)) else float(node.height)
    element = dict(element)

    if (tw, th) == (bw, bh):  # solo se movió
        element["x"] += tx - bx
        element["y"] += ty - by
        return element

    kind = element["type"]
    if kind in POINT_TYPES:
        points = element.get("points") or [0, 0]
        sx, sy = tw / bw, th / bh
        moved = [
            (tx + (element["x"] + px - bx) * sx, ty + (element["y"] + py - by) * sy)
            for px, py in zip(points[0::2], points[1::2], strict=True)
        ]
        ox, oy = moved[0]
        element["x"], element["y"] = ox, oy
        element["points"] = [v for px, py in moved for v in (px - ox, py - oy)]
        if kind in CONNECTOR_TYPES:
            element["width"], element["height"] = element["points"][-2], element["points"][-1]
    else:
        element["x"], element["y"], element["width"], element["height"] = tx, ty, tw, th
    return element


def _node_to_element(node: _Node) -> dict:
    original = _extension_element(node.collaboard)
    if original is None or not isinstance(node, JsonCanvasTextNode):
        return _standard_element(node)
    element = clean_element({**original, "id": node.id}, "")
    if element is None:  # extensión manipulada o de otra versión: vale el estándar
        return _standard_element(node)
    element.pop("authorId", None)

    if (node.x, node.y, node.width, node.height) != _node_box(element):
        element = _move_or_fit(element, node)
    if node.text != (element.get("text") or ""):
        if node.text:
            element["text"] = node.text
        else:
            element.pop("text", None)
    wanted = _to_hex(node.color)
    if wanted and not _same_color(wanted, _node_color(element)):
        _set_node_color(element, wanted)
    return element


def _edge_to_element(edge: JsonCanvasEdge, boxes: dict[str, tuple[int, int, int, int]]) -> dict:
    source, target = boxes[edge.fromNode], boxes[edge.toNode]
    from_side = edge.fromSide or _facing_side(source, target)
    to_side = edge.toSide or _facing_side(target, source)
    start, end = _anchors(source)[from_side], _anchors(target)[to_side]
    from_end, to_end = edge.fromEnd or "none", edge.toEnd or "arrow"
    if from_end == "arrow" and to_end == "none":  # la punta está en el origen: se invierte
        start, end = end, start
    kind = "arrow" if "arrow" in (from_end, to_end) else "line"

    original = _extension_element(edge.collaboard)
    element = clean_element({**original, "id": edge.id}, "") if original else None
    if element is not None and element["type"] == kind:
        element.pop("authorId", None)
        ends = _connector_ends(element)
        if ends is None or not (_same_point(ends[0], start) and _same_point(ends[1], end)):
            dx, dy = end[0] - start[0], end[1] - start[1]
            element.update(x=start[0], y=start[1], width=dx, height=dy, points=[0, 0, dx, dy])
    else:
        dx, dy = end[0] - start[0], end[1] - start[1]
        element = {
            "id": edge.id,
            "type": kind,
            "x": start[0],
            "y": start[1],
            "width": dx,
            "height": dy,
            "points": [0, 0, dx, dy],
            "fillColor": "transparent",
            "strokeColor": DEFAULT_STROKE,
            "strokeWidth": 2,
        }

    color = _to_hex(edge.color)
    if color and not _same_color(color, element.get("strokeColor")):
        element["strokeColor"] = color
    if (edge.label or "") != (element.get("text") or ""):
        if edge.label:
            element["text"] = edge.label
        else:
            element.pop("text", None)
    return element


def from_json_canvas(document: JsonCanvasDocument, author_id: str) -> list[dict]:
    """Documento JSON Canvas 1.0 -> elementos de la Pizarra listos para guardar.

    Lanza `CanvasImportError` con la ubicación de cada problema (formato de FastAPI 422).
    """
    errors: list[dict[str, Any]] = []

    def error(loc: list[Any], msg: str) -> None:
        errors.append({"loc": ["body", *loc], "msg": msg, "type": "value_error"})

    total = len(document.nodes) + len(document.edges)
    if total > MAX_ELEMENTS:
        error([], f"El tablero admite hasta {MAX_ELEMENTS} elementos y el documento trae {total}")

    # En la Pizarra nodos y aristas son elementos: sus id no pueden repetirse entre sí.
    seen: set[str] = set()
    for field, items in (("nodes", document.nodes), ("edges", document.edges)):
        for index, item in enumerate(items):
            if item.id in seen:
                error([field, index, "id"], f"El id '{item.id}' está repetido")
            seen.add(item.id)

    boxes = {n.id: (n.x, n.y, n.width, n.height) for n in document.nodes}
    for index, edge in enumerate(document.edges):
        for side in ("fromNode", "toNode"):
            if getattr(edge, side) not in boxes:
                error(["edges", index, side], f"El nodo '{getattr(edge, side)}' no existe")
    if errors:
        raise CanvasImportError(errors)

    elements: list[dict] = []
    for field, items, convert in (
        ("nodes", document.nodes, lambda n: _node_to_element(n)),
        ("edges", document.edges, lambda e: _edge_to_element(e, boxes)),
    ):
        for index, item in enumerate(items):
            element = clean_element(convert(item), author_id)
            if element is None:
                error([field, index], "El elemento resultante no es válido para la Pizarra")
            else:
                elements.append(element)
    if errors:
        raise CanvasImportError(errors)
    return elements
