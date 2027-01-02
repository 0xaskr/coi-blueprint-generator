"""布局和游戏蓝图编码共用的运输原型选择。"""

from __future__ import annotations

import math
from typing import Any, Mapping


_SHAPES = {
    "FlatConveyor": "FlatConveyor",
    "IoPortShape_FlatConveyor": "FlatConveyor",
    "LooseMaterialConveyor": "LooseMaterialConveyor",
    "IoPortShape_LooseMaterialConveyor": "LooseMaterialConveyor",
    "Pipe": "Pipe",
    "IoPortShape_Pipe": "Pipe",
    "MoltenMetalChannel": "MoltenMetalChannel",
    "IoPortShape_MoltenMetalChannel": "MoltenMetalChannel",
}


def normalize_shape(value: Any) -> str | None:
    return _SHAPES.get(str(value))


def transport_prototype(shape: Any, preferences: Mapping[str, Any]) -> str | None:
    normalized = normalize_shape(shape)
    if normalized is None:
        return None
    tier = preferences.get("transport_tier", preferences.get("belt_tier", 3))
    try:
        level = max(1, int(tier))
    except (TypeError, ValueError, OverflowError):
        level = 3
    if normalized == "FlatConveyor":
        return f"FlatConveyorT{min(3, level)}"
    if normalized == "LooseMaterialConveyor":
        return normalized if level == 1 else f"{normalized}T{min(4, level)}"
    if normalized == "Pipe":
        return f"PipeT{min(4, level)}"
    return normalized


def transport_capacity(snapshot: Mapping[str, Any], prototype: str) -> float | None:
    """只使用所选原型在快照中的正容量。"""
    transports = snapshot.get("transports", {})
    if not isinstance(transports, Mapping) or prototype not in transports:
        return None
    try:
        capacity = float(transports[prototype])
    except (TypeError, ValueError, OverflowError):
        return None
    return capacity if math.isfinite(capacity) and capacity > 0 else None


def available_transport(shape, request, snapshot) -> str | None:
    """自动档按形状分别选已解锁且有容量记录的最高档。显式档位仍由布局器严格核验。"""
    if request.preferences.get("transport_tier") != "auto":
        return transport_prototype(shape, request.preferences)
    locked = request.locked_prototypes or ()
    for tier in (4, 3, 2, 1):
        proto = transport_prototype(shape, {"transport_tier": tier})
        if proto and proto not in locked and transport_capacity(snapshot, proto):
            return proto
    return None
