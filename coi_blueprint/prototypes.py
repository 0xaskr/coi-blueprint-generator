"""校验离线原型快照，按直接解锁关系计算受限原型。"""

import math
import re
from graphlib import CycleError, TopologicalSorter
from typing import Any

from .transport import normalize_shape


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
    _views(machine.get("rotations"), "rotations")
    mirrors = _array(machine.get("reflections", []), "reflections")
    if mirrors:
        _views(mirrors, "reflections")
        _require(len(mirrors) == len(machine["rotations"]) == 4, "reflections")

        def signature(view):
            return sorted((p["name"], p["dir"], p["shape"], p["z"], p.get("transport_only"))
                          for p in view["ports"])

        ports = signature(machine["rotations"][0])
        _require(all(signature(view) == ports for view in mirrors), "reflections.ports")
    # 翻转和绕 Z 轴旋转不改变顶面。旧快照可整体缺少此字段。
    views = machine["rotations"] + mirrors
    if any("top_z_exclusive" in view for view in views):
        top = views[0].get("top_z_exclusive")
        _require(all(view.get("top_z_exclusive") == top for view in views), "top_z_exclusive")


def _views(views, name):
    seen = set()
    for item in _array(views, name):
        rot = _mapping(item, "rotation")
        for key in ("rot", "l", "r", "b", "t"):
            _require(type(rot.get(key)) is int, key)
        _require(rot["rot"] in range(4) and rot["rot"] not in seen, "rot")
        seen.add(rot["rot"])
        _require(rot["l"] <= rot["r"] and rot["b"] <= rot["t"], "bounds")
        if "top_z_exclusive" in rot:
            _require(type(rot["top_z_exclusive"]) is int and rot["top_z_exclusive"] > 0, "top_z_exclusive")
        if "column_heights" in rot:
            heights = _array(rot["column_heights"], "column_heights")
            _require(len(heights) == (rot["r"]-rot["l"]+1)*(rot["t"]-rot["b"]+1)
                     and all(type(z) is int and z >= 0 for z in heights)
                     and max(heights) == rot.get("top_z_exclusive"), "column_heights")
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
            if "transport_only" in port:
                _require(type(port["transport_only"]) is bool, "port.transport_only")


def _mini_zips(snapshot: dict) -> None:
    ids = set(snapshot["machines"]) | set(snapshot["transports"])
    for shape, item in _mapping(snapshot.get("mini_zips", {}), "mini_zips").items():
        _require(normalize_shape(shape) == shape, "mini_zips.shape")
        _mapping(item, "mini_zips.item")
        _require(_name(item.get("id")) and item["id"] not in ids, "mini_zips.id")
        ids.add(item["id"])
        _geometry(item)
        _require(len(item["rotations"]) == 4, "mini_zips.rotations")
        for rot in item["rotations"]:
            _require(all(rot[k] == 0 for k in ("l", "r", "b", "t"))
                     and rot["cells"] == [[0, 0]], "mini_zips.cells")
            ports = rot["ports"]
            _require(len(ports) == len({p["name"] for p in ports}) == 4
                     and {(p["dx"], p["dy"]) for p in ports} == {(0, 1), (0, -1), (1, 0), (-1, 0)},
                     "mini_zips.ports")
            for port in ports:
                _require(port["dir"] == "Any" and normalize_shape(port["shape"]) == shape
                         and port["x"] == port["y"] == port["z"] == 0, "mini_zips.port")


def _transfers(snapshot):
    for group in ("lifts", "balancers"):
        for key, proto in _mapping(snapshot.get(group, {}), group).items():
            _mapping(proto, group)
            views = proto.get("rotations")
            _views(views, group)
            _require(len(views) == 4, group)
            if group == "lifts":
                cap = proto.get("capacity")
                _require(type(cap) in (int, float) and 0 < cap < math.inf, "lifts.capacity")
            for r in views:
                ports = r["ports"]
                _require(ports and len({p["name"] for p in ports}) == len(ports), group)
                shape = normalize_shape(ports[0]["shape"])
                _require(shape and all(normalize_shape(p["shape"]) == shape and
                                       abs(p["dx"])+abs(p["dy"]) == 1 and [p["x"], p["y"]] in r["cells"]
                                       for p in ports), group)
                if group == "balancers":
                    _require(key == f"Zipper_IoPortShape_{shape}" and len(ports) == 8
                             and all(p["dir"] == "Any" and p["z"] == 0 and p.get("transport_only")
                                     for p in ports), "balancers.ports")
                    continue
                _require(len(ports) == len(r["cells"]) == 2 and shape in ("FlatConveyor", "LooseMaterialConveyor")
                         and {p["dir"] for p in ports} == {"Input", "Output"}, "lifts.ports")
                low, high = sorted(ports, key=lambda p: p["z"])
                suffix = "_" if low["dir"] == "Input" else "__"
                _require(key == f"LiftIoPortShape_{shape}{suffix}{high['z']}"
                         and low["z"] == 0 < high["z"] and all(not p.get("transport_only", True) for p in ports)
                         and all(low[k]-high[k] == low["d"+k] == -high["d"+k] for k in ("x", "y")), "lifts.ports")


def _transport_geometry(snapshot: dict) -> None:
    geometry = _mapping(snapshot["transport_geometry"], "transport_geometry")
    _require(geometry.keys() == snapshot["transports"].keys(), "transport_geometry")
    for item in geometry.values():
        _mapping(item, "transport_geometry.item")
        for key in ("can_go_up_down", "needs_pillars", "needs_pillars_at_ground"):
            _require(type(item.get(key)) is bool, f"transport_geometry.{key}")
        for key in ("z_step_length", "max_pillar_support_radius", "max_pillar_height"):
            _require(type(item.get(key)) is int and 0 <= item[key] <= 2**31 - 1,
                     f"transport_geometry.{key}")
        # 原版 ZStepLength 以 RelTile1i.MaxValue 表示禁止升降。
        _require(item["can_go_up_down"] == (item["z_step_length"] < 2**31 - 1),
                 "transport_geometry.can_go_up_down")
        _require(not item["needs_pillars_at_ground"] or item["needs_pillars"],
                 "transport_geometry.needs_pillars_at_ground")
        _require(not item["needs_pillars"] or item["max_pillar_height"] > 0,
                 "transport_geometry.max_pillar_height")


def _static_layouts(snapshot: dict) -> None:
    for layout in _mapping(snapshot["static_layouts"], "static_layouts").values():
        _mapping(layout, "static_layouts.item")
        runs = _array(layout.get("runs"), "static_layouts.runs")
        origins = _array(layout.get("origins"), "static_layouts.origins")
        _require(bool(runs) and len(origins) == 8, "static_layouts")
        for rows, length in ((runs, 5), (origins, 2)):
            _require(all(isinstance(row, list) and len(row) == length and all(type(n) is int for n in row)
                         for row in rows), "static_layouts.coordinates")
        _require(all(left <= right and height > 0 for left, right, _, _, height in runs), "static_layouts.runs")
        for port in _array(layout.get("ports"), "static_layouts.ports"):
            _mapping(port, "static_layouts.port")
            _require(all(type(port.get(k)) is int for k in ("x", "y", "z", "dx", "dy"))
                     and abs(port["dx"])+abs(port["dy"]) == 1 and _name(port.get("shape"))
                     and port.get("dir") in ("Input", "Output", "Any"), "static_layouts.port")
    for item in snapshot.get("transport_geometry", {}).values():
        _require(_name(item.get("shape")), "transport_geometry.shape")


def _version(value: str) -> str:
    return value + ".0" if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value) else value


def _cycle(recipe: dict) -> None:
    cycle = _mapping(recipe["cycle"], "recipe.cycle")
    seconds = cycle.get("seconds")
    power = cycle.get("power_kw")
    _require(type(seconds) in (int, float) and 0 < seconds < math.inf, "cycle.seconds")
    _require(type(power) in (int, float) and 0 <= power < math.inf, "cycle.power_kw")
    for key in ("inputs", "outputs"):
        quantities = _mapping(cycle.get(key), f"cycle.{key}")
        _require(quantities.keys() == recipe[key].keys(), f"cycle.{key}")
        for quantity in quantities.values():
            # 原版用 0 表示运行时决定产量的输出。
            _require(type(quantity) is int and quantity >= (1 if key == "inputs" else 0),
                     f"cycle.{key}")


def validate_snapshot(snapshot: dict[str, Any], *sources: dict) -> None:
    _mapping(snapshot, "prototype_snapshot")
    _require(type(snapshot.get("schema")) is int and snapshot["schema"] == 1, "schema")
    version = snapshot.get("game_version")
    build = snapshot.get("steam_build")
    _require(_name(version) and version != "unknown", "game_version")
    _require(_name(build) and bool(re.fullmatch("[1-9][0-9]*", build)), "steam_build")
    if "game_display_version" in snapshot:
        _require(_name(snapshot["game_display_version"]), "game_display_version")
    for source in sources:
        expected = source.get("game_version", version)
        if not _name(expected) or _version(expected) != _version(version):
            raise ValueError("原型快照与规则包游戏版本不一致")
        if source.get("steam_build", build) != build:
            raise ValueError("原型快照与规则包构建 steam_build 不一致")
    for key in ("save_version", "library_version"):
        _require(key in snapshot and (snapshot[key] is None or
                 (type(snapshot[key]) is int and snapshot[key] >= 0)), key)
    for product in _mapping(snapshot.get("products", {}), "products").values():
        _mapping(product, "product")
        _require(_name(product.get("type")), "product.type")
        _require(type(product.get("is_recyclable")) is bool, "product.is_recyclable")
    for model, machine in _mapping(snapshot.get("machines"), "machines").items():
        _geometry(_mapping(machine, "machine"))
        recipes = _mapping(machine.get("recipes"), "recipes")
        if "fixed_recipe" in machine:
            _require(machine["fixed_recipe"] is True and set(recipes) == {model}
                     and "crop_slots" not in machine, "machine.fixed_recipe")
        if "crop_slots" in machine:
            _require(type(machine["crop_slots"]) is int and machine["crop_slots"] == 4
                     and bool(recipes), "machine.crop_slots")
        for recipe in recipes.values():
            _mapping(recipe, "recipe")
            for key in ("inputs", "outputs"):
                for ports in _mapping(recipe.get(key), key).values():
                    _names(ports, key)
                if "products" in snapshot:
                    _require(recipe[key].keys() <= snapshot["products"].keys(), f"recipe.{key} product")
            if "cycle" in recipe:
                _cycle(recipe)
            if "crop_slots" in machine:
                _require(not recipe["inputs"] and len(recipe["outputs"]) == 1
                         and "cycle" in recipe, "machine.crop_slots")
    for rate in _mapping(snapshot.get("transports"), "transports").values():
        _require(type(rate) in (int, float) and 0 <= rate < math.inf, "transports")
    if "transport_geometry" in snapshot:
        _transport_geometry(snapshot)
    if "static_layouts" in snapshot:
        _static_layouts(snapshot)
    for key, store in _mapping(snapshot.get("storages", {}), "storages").items():
        _mapping(store, "storage")
        _names(store.get("products"), "storage.products")
        _require(set(store["products"]) <= snapshot.get("products", {}).keys(), "storage.products")
        _require(key not in snapshot["machines"] and bool(store.get("rotations")), "storage.rotations")
        _views(store["rotations"], "storage.rotations")
    if "max_port_per_60" in snapshot:
        rate = snapshot["max_port_per_60"]
        _require(type(rate) in (int, float) and 0 < rate < math.inf, "max_port_per_60")
    _mini_zips(snapshot)
    _transfers(snapshot)

    parents = {}
    for node in _array(snapshot.get("research"), "research"):
        _mapping(node, "research")
        _require(_name(node.get("id")) and node["id"] not in parents, "research.id")
        if "grid" in node:
            grid = _array(node["grid"], "research.grid")
            _require(len(grid) == 2 and all(type(n) is int for n in grid), "research.grid")
        if "name" in node:
            _require(_name(node["name"]), "research.name")
        if "obsolete" in node:
            _require(type(node["obsolete"]) is bool, "research.obsolete")
        for key in ("initial", "any_parent"):
            _require(type(node.get(key)) is bool, f"research.{key}")
        for key in ("parents", "unlocks"):
            _names(node.get(key), f"research.{key}")
        if "unlock_names" in node:
            names = _mapping(node["unlock_names"], "research.unlock_names")
            _require(all(k in node["unlocks"] and _name(v) for k, v in names.items()), "research.unlock_names")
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
