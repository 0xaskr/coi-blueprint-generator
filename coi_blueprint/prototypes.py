"""校验离线原型快照，按直接解锁关系计算受限原型。"""

import math
import re
from graphlib import CycleError, TopologicalSorter
from typing import Any


def _require(condition: bool, field: str) -> None:
    if not condition:
        raise ValueError(f"原型快照字段缺失或无效 {field}")


def _name(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _mapping(value: Any, field: str) -> dict:
    _require(isinstance(value, dict) and all(map(_name, value)), field)
    return value


def _array(value: Any, field: str) -> list:
    _require(isinstance(value, list), field)
    return value


def _names(value: Any, field: str) -> None:
    _require(all(map(_name, _array(value, field))), field)


def _geometry(machine: dict) -> None:
    seen = set()
    for item in _array(machine.get("rotations"), "rotations"):
        rot = _mapping(item, "rotation")
        for key in ("rot", "l", "r", "b", "t"):
            _require(type(rot.get(key)) is int, key)
        _require(rot["rot"] in range(4) and rot["rot"] not in seen, "rot")
        seen.add(rot["rot"])
        _require(rot["l"] <= rot["r"] and rot["b"] <= rot["t"], "bounds")
        for cell in _array(rot.get("cells"), "cells"):
            _require(isinstance(cell, list) and len(cell) == 2
                     and all(type(v) is int for v in cell)
                     and rot["l"] <= cell[0] <= rot["r"]
                     and rot["b"] <= cell[1] <= rot["t"], "cells")
        for port in _array(rot.get("ports"), "ports"):
            _mapping(port, "port")
            for key in ("name", "dir", "shape"):
                _require(_name(port.get(key)), f"port.{key}")
            for key in ("x", "y", "z", "dx", "dy"):
                _require(type(port.get(key)) is int, f"port.{key}")


def _version(value: str) -> str:
    return value + ".0" if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value) else value


def validate_snapshot(snapshot: dict[str, Any], *sources: dict) -> None:
    _mapping(snapshot, "prototype_snapshot")
    _require(type(snapshot.get("schema")) is int and snapshot["schema"] == 1, "schema")
    version = snapshot.get("game_version")
    build = snapshot.get("steam_build")
    _require(_name(version) and version != "unknown", "game_version")
    _require(_name(build) and bool(re.fullmatch("[1-9][0-9]*", build)), "steam_build")
    for source in sources:
        expected = source.get("game_version", version)
        if not _name(expected) or _version(expected) != _version(version):
            raise ValueError("原型快照与规则包游戏版本不一致")
        if source.get("steam_build", build) != build:
            raise ValueError("原型快照与规则包构建 steam_build 不一致")
    for key in ("save_version", "library_version"):
        _require(key in snapshot and (snapshot[key] is None or
                 (type(snapshot[key]) is int and snapshot[key] >= 0)), key)
    for machine in _mapping(snapshot.get("machines"), "machines").values():
        _geometry(_mapping(machine, "machine"))
        for recipe in _mapping(machine.get("recipes"), "recipes").values():
            _mapping(recipe, "recipe")
            for key in ("inputs", "outputs"):
                for ports in _mapping(recipe.get(key), key).values():
                    _names(ports, key)
    for rate in _mapping(snapshot.get("transports"), "transports").values():
        _require(type(rate) in (int, float) and 0 <= rate < math.inf, "transports")

    parents = {}
    for node in _array(snapshot.get("research"), "research"):
        _mapping(node, "research")
        _require(_name(node.get("id")) and node["id"] not in parents, "research.id")
        for key in ("initial", "any_parent"):
            _require(type(node.get(key)) is bool, f"research.{key}")
        for key in ("parents", "unlocks"):
            _names(node.get(key), f"research.{key}")
        parents[node["id"]] = node["parents"]
    _require(all(p in parents for group in parents.values() for p in group), "research.parents")
    try:
        TopologicalSorter(parents).prepare()
    except CycleError as exc:
        raise ValueError("科技前置关系存在循环") from exc
    _names(snapshot.get("gaps", []), "gaps")


def research_available(snapshot: dict | None) -> bool:
    return bool(snapshot and snapshot["research"] and not any(
        gap.startswith("research unlocks unavailable") for gap in snapshot.get("gaps", [])
    ))


def locked_prototypes(snapshot: dict | None, completed: frozenset[str]) -> set[str]:
    if not research_available(snapshot):
        raise ValueError("缺少可用科技解锁图，无法核验显式科技进度")
    nodes = {node["id"]: node for node in snapshot["research"]}
    unknown = completed - nodes.keys()
    if unknown:
        raise ValueError("未知科技 ID " + ", ".join(sorted(unknown)))
    initial = {key for key, node in nodes.items() if node["initial"]}
    active = completed | initial
    for key in sorted(completed - initial):
        node = nodes[key]
        parents = node["parents"]
        check = any if node["any_parent"] else all
        if parents and not check(parent in active for parent in parents):
            missing = sorted(set(parents) - active)
            raise ValueError(f"科技 {key} 未满足前置条件 {', '.join(missing)}")
    restricted = {proto for node in nodes.values() for proto in node["unlocks"]}
    unlocked = {proto for key in active for proto in nodes[key]["unlocks"]}
    return restricted - unlocked
