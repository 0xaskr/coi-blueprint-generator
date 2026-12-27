"""布局和游戏蓝图编码共用的运输原型选择。"""

from __future__ import annotations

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


def choose_transport(snapshot: Mapping[str, Any], shape: Any, tier: Any) -> tuple[str, float] | None:
    """返回运输原型和快照容量，缺少明确快照记录时返回 None。"""

    normalized = normalize_shape(shape)
    if normalized is None:
        return None
    try:
        level = max(1, int(tier))
    except (TypeError, ValueError):
        level = 1
    if normalized == "FlatConveyor":
        prototype = f"FlatConveyorT{min(3, level)}"
    elif normalized == "LooseMaterialConveyor":
        prototype = "LooseMaterialConveyor" if level <= 1 else f"LooseMaterialConveyorT{min(4, max(2, level))}"
    elif normalized == "Pipe":
        prototype = f"PipeT{min(4, level)}"
    else:
        prototype = normalized
    transports = snapshot.get("transports", {})
    if not isinstance(transports, Mapping) or prototype not in transports:
        return None
    try:
        capacity = float(transports[prototype])
    except (TypeError, ValueError):
        return None
    if capacity <= 0:
        return None
    return prototype, capacity
