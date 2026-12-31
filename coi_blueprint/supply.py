"""对向机器共用外供。把被两侧端口堵住的三格通道压成两格。"""

from dataclasses import replace
from itertools import combinations

from .compact import _front, _route
from .dense import contacts_ok


def _banks(machines, network):
    connected = {(k.target, k.input) for k in network.links}
    for e in machines.values():
        if not e.recipe:
            continue
        for direction in range(4):
            slots = [i for i, p in enumerate(e.ports) if p.direction == direction
                     and p.id.startswith("in:") and (e.id, i) not in connected]
            if len(slots) < 3:
                continue
            axis = (direction+1) % 2
            row = {_front(e, i)[1-axis]: e.ports[i].material for i in slots}
            yield e, direction, _front(e, slots[0])[axis], row


def _opposed(best, network):
    faces = list(_banks(best.machines, network))
    for a, direction, u, row in faces:
        if direction not in (1, 2):
            continue
        for b, other, v, column in faces:
            if (direction+2) % 4 != other or v-u != 2:
                continue
            common = sorted(row.keys() & column.keys())
            if len(common) != 2 or common[1]-common[0] != 1:
                continue
            for pair in combinations(sorted(set(row.values()) & set(column.values())), 2):
                yield a, b, direction, u, common, pair


def _align(options, e, pair, common, axis):
    for p in options:
        if (p.rotation, p.mirror) != (e.rotation, e.mirror):
            continue
        p = replace(p, x=e.x, y=e.y)
        attached = {q.material: _front(p, i)[1-axis] for i, q in enumerate(p.ports) if q.id.startswith("in:")}
        if all(attached.get(material) == cell for material, cell in zip(pair, common)):
            return p


def tighten(best, network, rebuild, snapshot, width, length):
    feeds = []
    while True:
        for a, b, direction, cut, common, pair in _opposed(best, network):
            proposed = feeds + [[a.id, b.id, material] for material in pair]
            trial = rebuild(proposed)
            if trial.diagnostics:
                continue
            options = trial.with_reflections().variants
            axis = (direction+1) % 2
            machines = best.machines.copy()
            for e in (a, b):
                p = _align(options[e.id], e, pair, common, axis)
                if not p:
                    break
                machines[e.id] = p
            else:
                for key, e in machines.items():
                    if e.position[axis] > cut:
                        machines[key] = replace(e, x=e.x-(axis == 0), y=e.y-(axis == 1))
                # 两个三通对角放置，一边直连，一边用一格带。外供从过道两端进入。
                for i, across in enumerate(common):
                    along = cut + int(any(_front(a, j)[1-axis] == across + (2*i-1)
                                          for j, p in enumerate(a.ports) if p.direction == direction))
                    x, y = (along, across) if axis == 0 else (across, along)
                    dirs = ((3, 1) if axis == 1 else (0, 2))[i], (direction+2) % 4, direction
                    key = f"supply-{len(feeds)+i+1}"
                    pose = next(p for p in options[key] if tuple(q.direction for q in p.ports) == dirs)
                    machines[key] = replace(pose, x=x, y=y)
                candidate = _route(machines, trial.links, width, length)
                if candidate and candidate.score < best.score and contacts_ok(candidate, snapshot):
                    best, network, feeds = candidate, trial, proposed
                    break
        else:
            return best, network, feeds
