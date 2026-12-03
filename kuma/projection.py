"""Deterministic Bagua coordinate classification."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

ROUTER_VERSION = "v1"
# Yao bits are ordered bottom-to-top: X/Y/Z correspond to the canonical tuple.
REGISTER_BY_BITS = {
    (0, 0, 0): "KUN", (0, 0, 1): "GEN", (0, 1, 0): "KAN", (0, 1, 1): "XUN",
    (1, 0, 0): "ZHEN", (1, 0, 1): "LI", (1, 1, 0): "DUI", (1, 1, 1): "QIAN",
}
BUCKET_BY_REGISTER = {name: index for index, name in enumerate(
    ("KUN", "GEN", "KAN", "XUN", "ZHEN", "LI", "DUI", "QIAN"), 1)}


def clamp(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def _bits(coords: Sequence[float], y_dampen: float) -> tuple[int, int, int]:
    if len(coords) != 3:
        raise ValueError("XYZ coordinates must contain exactly three values")
    effective = [clamp(float(v)) for v in coords]
    effective[1] = clamp(effective[1] * y_dampen)
    return tuple(int(v >= 0.5) for v in effective)  # type: ignore[return-value]


def _zero(coords: Sequence[float]) -> bool:
    return len(coords) == 3 and all(float(v) == 0.0 for v in coords)


@dataclass(frozen=True)
class Route:
    inner: tuple[float, float, float]
    outer: tuple[float, float, float]
    bucket: int
    inner_register: str
    outer_register: str
    yao_inner: tuple[int, int, int]
    yao_outer: tuple[int, int, int]
    hex_code: int
    hex_ssot: str
    reason: str


def route(inner: Sequence[float], outer: Sequence[float], *, y_dampen: float = 0.25) -> Route:
    if not 0.0 <= y_dampen <= 1.0:
        raise ValueError("y_dampen must be between 0 and 1")
    if len(inner) != 3 or len(outer) != 3:
        raise ValueError("inner and outer coordinates must each have three values")
    inner_raw = tuple(clamp(float(v)) for v in inner)
    outer_raw = tuple(clamp(float(v)) for v in outer)
    ibits, obits = _bits(inner_raw, y_dampen), _bits(outer_raw, y_dampen)
    ir = "INEFFABLE" if _zero(inner_raw) else REGISTER_BY_BITS[ibits]
    or_ = "INEFFABLE" if _zero(outer_raw) else REGISTER_BY_BITS[obits]
    bucket = 9 if _zero(inner_raw) else BUCKET_BY_REGISTER[ir]
    code = sum(bit << (5 - index) for index, bit in enumerate((*obits, *ibits)))
    ssot = f"0x{code:02x}[o:{or_}/i:{ir}]"
    reason = "true zero-energy coordinates" if bucket == 9 else "axis-projected normalized coordinates"
    return Route(inner_raw, outer_raw, bucket, ir, or_, ibits, obits, code, ssot, reason)
