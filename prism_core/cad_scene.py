"""Validated scene details emitted by CAD scripts and consumed by the renderer."""

from __future__ import annotations

import math
from typing import Any


DETAIL_PROMPT = """Optional render details, in meters; call only as needed:
detail("inscription", text, (x,y,z), height, max_width) places centered lettering
on a vertical surface facing -Y. y must sit just in front of that surface. Use one
call per line for plaques with known line breaks, with z as each baseline.
detail("cascade", (x,y,z), width, fall, outward) makes irregular water streams,
spray and foam. Place at a solid spout, with positive outward toward -Y and fall
ending at the water surface. Create the receiving pool as a closed WATER solid.
detail("pine", (x,y,z), height), detail("lamp", (x,y,z), height) add local kit assets.
detail("house", (x,y,z), width, floors, "ochre") adds a contextual façade facing -Y.
House colors: ochre, ivory, rust. House origin is its left edge.
detail("camera", (x,y,z), (target_x,target_y,target_z), lens_mm) is optional.
Choose details and positions from the user's reference. No filesystem paths."""

_LIMITS = {"inscription": 18, "cascade": 14, "pine": 8, "lamp": 8, "house": 6, "camera": 1}


def _number(value: Any, minimum: float, maximum: float) -> bool:
    return type(value) in (float, int) and minimum <= value <= maximum and math.isfinite(value)


def _point(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(_number(v, -1000, 1000) for v in value)


def _valid(kind: str, args: list) -> bool:
    if kind == "inscription" and len(args) == 4:
        message, position, height, width = args
        return (isinstance(message, str) and 0 < len(message) <= 420 and message.isprintable()
                and _point(position) and _number(height, .01, 3) and _number(width, .05, 50))
    if kind == "cascade" and len(args) == 4:
        position, width, fall, outward = args
        return _point(position) and _number(width, .04, 6) and _number(fall, .06, 15) and _number(outward, .02, 6)
    if kind in {"pine", "lamp"} and len(args) == 2:
        return _point(args[0]) and _number(args[1], .4, 25 if kind == "pine" else 10)
    if kind == "house" and len(args) == 4:
        position, width, floors, style = args
        return (_point(position) and _number(width, 2, 20) and type(floors) is int
                and 1 <= floors <= 4 and style in ("ochre", "ivory", "rust"))
    if kind == "camera" and len(args) == 3:
        return _point(args[0]) and _point(args[1]) and args[0] != args[1] and _number(args[2], 22, 100)
    return False


def validate_details(details: Any) -> list:
    if not isinstance(details, list) or len(details) > sum(_LIMITS.values()):
        raise ValueError("Dettagli della scena CAD non validi.")
    counts: dict[str, int] = {}
    for row in details:
        if not isinstance(row, list) or not row or not isinstance(row[0], str):
            raise ValueError("Dichiarazione detail() non valida.")
        kind, *args = row
        counts[kind] = counts.get(kind, 0) + 1
        if counts[kind] > _LIMITS.get(kind, 0) or not _valid(kind, args):
            raise ValueError(f"Argomenti o limite non validi per detail({kind!r}).")
    return details
