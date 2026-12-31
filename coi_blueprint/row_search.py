"""按端口方向生成整排、对置双排和刚性工序链，外围设备留给退火。"""

from collections import defaultdict
from math import ceil
from random import Random


def _orientation(e, direction):
    return sum(p.direction == (direction if p.id.startswith("out:") else (direction+2) % 4) for p in e.ports)


class Rows:
    def __init__(self, variants, groups):
        self.variants = variants
        self.area = sum(ps[0].width*ps[0].length for ps in variants.values())
        self.recipes = defaultdict(list)
        for k, ps in variants.items():
            if ps[0].recipe and ps[0].width*ps[0].length > 1:
                self.recipes[ps[0].recipe].append(k)
        self.longest = max(map(len, self.recipes.values()), default=0)
        # 不可抬升的物流优先。只在实体连接本身构成无环链或末级扇出时固定相对次序。
        self.rigid = defaultdict(list)
        self.flat = set()
        sinks = set()
        for t in groups:
            if t.edge.transport != "MoltenMetalChannel":
                continue
            self.flat.add(t.edge.material)
            starts = [k for k, _, rate in t.ends if rate > 0]
            ends = [k for k, _, rate in t.ends if rate < 0]
            if len(starts) != 1 or any(k in sinks for k in ends):
                self.rigid.clear()
                break
            self.rigid[starts[0]].extend(ends)
            sinks.update(ends)
        self.stages = self._stages(groups)
        self.predecessor = {children[0]: parent for parent, children in self.rigid.items() if len(children) == 1}
        self.foldable = bool(self.predecessor and any(len(stage) > 1 for stage in self.stages)
                             and all(ps[0].ports and all(p.direction % 2 for p in ps[0].ports)
                                     for ps in variants.values() if ps[0].recipe))
        self.chains = []
        for k in self.rigid:
            if k in sinks:
                continue
            row = [k]
            while len(children := self.rigid.get(row[-1], ())) == 1:
                row.append(children[0])
            if len(children) <= 2 and all(child not in self.rigid for child in children):
                self.chains.append((row, children))

    def _stages(self, groups):
        """按工序 DAG 的最长前缀分层，循环回用网络交给自由摆放。"""
        incoming = {recipe: set() for recipe in self.recipes}
        for group in groups:
            sources = {self.variants[k][0].recipe for k, _, rate in group.ends if rate > 0}
            for k, _, rate in group.ends:
                recipe = self.variants[k][0].recipe
                if rate < 0 and recipe in incoming:
                    incoming[recipe].update(sources.intersection(incoming))
        layers = []
        while incoming:
            stage = [k for k, deps in incoming.items() if not deps]
            if not stage:
                return []
            layers.append([self.recipes[k] for k in stage])
            for k in stage:
                del incoming[k]
            for deps in incoming.values():
                deps.difference_update(stage)
        return layers

    def folded(self, seed):
        """同阶段的短工序上下拼，长工序可折成多列。末端按刚性输入口对齐。"""
        rng = Random(seed*127)

        def model(keys):
            return self.variants[keys[0]][0]

        def height(keys):
            return model(keys).length * len(keys)

        height_limit = max(map(height, self.recipes.values())) + seed % 3
        margin = max((ps[0].width for ps in self.variants.values() if ps[0].metadata.get("stored_product")), default=0)
        pos = {}
        x = margin+rng.randint(1, 2)
        for index, layer in enumerate(self.stages):
            available = height_limit
            stacks = []
            for slot, keys in enumerate(sorted(layer, key=height)):
                e = model(keys)
                capacity = available//e.length
                if not capacity:
                    return
                columns = ceil(len(keys)/capacity)
                count = ceil(len(keys)/columns)
                bands = [keys[i:i+count] for i in range(0, len(keys), count)]
                gaps = [rng.randint(1, max(2, len(e.ports)-1)) for _ in bands[1:]]
                width = len(bands)*e.width + sum(gaps)
                stacks.append((bands, gaps, width))
                available -= height(bands[0])
            width = max(total for _, _, total in stacks)
            y = 0
            if len(stacks) > 1:
                rng.shuffle(stacks)
            for j, (bands, gaps, total) in enumerate(stacks):
                if len(stacks) == 1:
                    y = rng.randint(0, available)
                elif j == 1:
                    y += available
                left = x + (rng.randint(0, width-total) if width > total else 0)
                for band, gap in zip(bands, [*gaps, 0]):
                    top = y
                    for key in band:
                        poses = self.variants[key]
                        choices = [i for i, p in enumerate(poses) if p.width == poses[0].width and p.ports
                                   and p.ports[0].direction == 3]
                        if not choices:
                            return
                        v = rng.choice(choices)
                        py = top
                        if key in self.predecessor:
                            parent = self.predecessor[key]
                            if parent not in pos:
                                return
                            _, py, prev = pos[parent]
                            source = self.variants[parent][prev]
                            match = next(((a, b) for a in source.ports for b in poses[v].ports
                                          if a.material == b.material and a.material in self.flat
                                          and (a.direction, b.direction) == (1, 3)), None)
                            if not match:
                                return
                            py += match[0].offset[1]-match[1].offset[1]
                        pos[key] = left, py, v
                        top += poses[v].length
                    left += model(band).width + gap
                y += height(bands[0])
            x += width
            if index+1 < len(self.stages):
                following = self.stages[index+1]
                paired = all(k in self.predecessor for keys in following for k in keys)
                minimum = 0 if paired else 1 if len(model(layer[0]).ports) <= 2 else 2
                x += minimum+rng.randrange(2)
        return x+margin+1, height_limit, pos

    def _line(self, chain, rng, gap):
        row, children = chain
        parts = {}
        x = last = 0
        for i, key in enumerate(row):
            choices = []
            poses = self.variants[key]
            for j, e in enumerate(poses):
                if all(p.direction == (3 if p.id.startswith("in:") else 1)
                       for p in e.ports if p.material in self.flat):
                    choices.append((_orientation(e, 1), rng.random(), j))
            if not choices:
                return
            j = max(choices)[-1]
            e = poses[j]
            y = last-next((p.offset[1] for p in e.ports if p.id.startswith("in:") and p.material in self.flat), 0)
            parts[key] = x, y, j
            last = y+next((p.offset[1] for p in e.ports if p.id.startswith("out:") and p.material in self.flat), 0)
            x += e.width+(gap if i == 0 else max(1, gap-1))
        if children:
            # 扇出可把下游横着摆，共用一条横向浇道。过长的设备直接叠排，避免宽度翻倍。
            offset = min_y = 0
            for child in reversed(children):
                poses = self.variants[child]
                straight = [i for i, e in enumerate(poses) if any(
                    p.material in self.flat and p.direction == 3 for p in e.ports)]
                turn = [i for i, e in enumerate(poses) if any(
                    p.material in self.flat and p.direction == 0 for p in e.ports)]
                if not straight or not turn:
                    return
                e = poses[straight[0]]
                across = e.width < e.length
                j = rng.choice(turn if across else straight)
                parts[child] = x+offset, min_y+(2 if across else 0), j
                if across:
                    offset += poses[j].width
                else:
                    min_y += poses[j].length
        top = min(y for x, y, j in parts.values())
        bottom = max(y+self.variants[key][j].length for key, (x, y, j) in parts.items())
        return {k: (x, y-top, j) for k, (x, y, j) in parts.items()}, bottom-top

    def line(self, seed, density, *, shift=False):
        rng = Random(seed*7)
        gap = 3 if seed < 128 else (2, 4)[seed % 2]
        positions = {}
        height = 0
        shapes = {}
        for chain in self.chains:
            keys = [*chain[0], *chain[1]]
            signature = tuple(self.variants[k][0].recipe for k in keys)
            if signature not in shapes or seed % 6 == 5:
                result = self._line(chain, rng, gap)
                if not result:
                    return
                row, pitch = result
                shapes[signature] = [row[k] for k in keys], pitch
            row, pitch = shapes[signature]
            for key, (x, y, j) in zip(keys, row):
                if j >= len(self.variants[key]):
                    return
                positions[key] = x, height+y, j
            height += pitch + int(bool(chain[1]) and seed % 4 == 3)
        if not height:
            return
        width = max(x+self.variants[k][j].width for k, (x, y, j) in positions.items())
        h = height + 2 + seed % 4
        w = int(self.area*density / h)
        if w < width+4:
            return
        free = w-width
        left = max(3, min(free-1, (free-2)//2+rng.randint(-6, 6)))
        if shift:
            left = Random(seed*31).randint(3, max(3, free-2))
        top = (h-height)//2
        return w, h, {k: (x+left, y+top, j) for k, (x, y, j) in positions.items()}

    def aisle(self, seed):
        """两列设备对置，共用一格走廊。强制相同物料的开口对齐，走廊内可直接分合流。"""
        keys = next(iter(self.recipes.values()))
        if len(keys) % 2:
            return
        poses = self.variants[keys[0]]
        e = poses[0]
        if not e.ports or any(p.direction % 2 == 0 for p in e.ports):
            return
        rng = Random(seed*19)
        two_sides = len({p.direction for p in e.ports}) > 1
        direction = 3 if two_sides and seed % 2 else 1
        left = (1+seed//2 % 2) if two_sides else 0
        right = (1+seed//4 % 2) if two_sides else 0
        gap = 1+seed//8 % 2 if two_sides else 1
        width = 2*e.width+gap+left+right
        top = max((v[0].length for v in self.variants.values() if v[0].metadata.get("stored_product")), default=0)
        top += seed//16 % 2
        count = len(keys)//2
        pos = {}
        other = None
        for col, d in enumerate((direction, 4-direction)):
            choices = [j for j, p in enumerate(poses) if p.width == e.width and p.ports[0].direction == d
                       and (other is None or gap > 1 or all(a.offset[1] == b.offset[1]
                            for a, b in zip(p.ports, other.ports)))]
            if not choices:
                return
            j = rng.choice(choices)
            other = poses[j]
            for i in range(count):
                pos[keys[col*count+i]] = left+col*(e.width+gap), top+i*e.length, j
        return width, top+count*e.length, pos

    def pair(self, seed, wide):
        """相同机器成列对放，枚举朝向、每列台数、侧面口错位和仓储端空地。"""
        rng = Random(seed*11)
        keys = next(iter(self.recipes.values()))
        poses = self.variants[keys[0]]
        n = len(keys)
        columns = 4 if n >= 20 and seed % 4 else 2 if n % 2 == 0 else 1
        rows = ceil(n/columns)
        best = max(_orientation(e, 1) for e in poses)
        e = rng.choice([u for u in poses if _orientation(u, 1) == best])
        side = any(p.direction % 2 == 0 for p in e.ports)
        pitch = e.length+side
        shifts = {d: [j for j, v in enumerate(poses) if v.width == e.width and all(
            (a.direction == b.direction if a.direction % 2 == 0 else
             (a.direction if d == 1 else (a.direction+2) % 4) == b.direction)
            for a, b in zip(e.ports, v.ports))] for d in (1, -1)}
        if not all(shifts.values()):
            return
        left, right = (sum(p.direction == d for p in e.ports) for d in (3, 1))
        clearance = {-1: min(3, left), 1: min(3, right)}
        extra = rng.randrange(3) if n >= 12 else 0
        signs = ([1, -1], [-1, 1], [1, 1])[seed % 3] * columns
        if not wide:
            clearance = {key: (rng.choice((1, 1, 2)) if value else 0) for key, value in clearance.items()}
            if not left:
                signs = [1, -1] * columns
        x = clearance[-signs[0]] + extra
        positions = {}
        for i, d in enumerate(signs[:columns]):
            if i:
                gap = clearance[signs[i-1]] + clearance[-d]
                if d != signs[i-1] and n <= 16:
                    gap = max(1, gap-rng.randint(0, 2))
                if not wide:
                    gap = rng.choice((1, 2, 2, 3))
                x += gap + extra
            one = rng.choice(shifts[d])
            for j, key in enumerate(keys[i*rows:(i+1)*rows]):
                idx = one if seed % 2 else rng.choice(shifts[d])
                positions[key] = x, pitch*j+int(any(p.direction == 0 for p in e.ports)), idx
            x += e.width
        w = x + clearance[signs[columns-1]] + extra
        largest = max((v[0].width for v in self.variants.values() if v[0].metadata.get("external_ports")), default=0)
        space = largest+(rng.randint(1, 8) if wide else rng.randint(0, 1))
        if wide:
            w += rng.randrange(4)
        top = rng.choice([0, space//2 if space >= 2*largest else 0, space])
        return w, rows*pitch + space, {k: (x, y+top, j) for k, (x, y, j) in positions.items()}

    def strips(self, seed, gap, *, narrow=False):
        """多工序按同配方切成平行条带。短条带拼成一列，剩余空间安排仓储。"""
        rng = Random(seed*11)
        size = self.longest
        rows = max(4, size//3) if seed % 3 else rng.choice([4, 6, 8, 10, 12])
        seq = list(self.recipes.values())
        rng.shuffle(seq)
        stripes = [keys[i:i+rows] for keys in seq for i in range(0, len(keys), rows)]
        lengths = [sum(self.variants[k][0].length for k in stripe) for stripe in stripes]
        height = max(lengths)
        cols = []
        heights = []
        for stripe, length in zip(stripes, lengths):
            if heights and heights[-1]+length <= height:
                cols[-1] += stripe
                heights[-1] += length
            else:
                cols.append(stripe[:])
                heights.append(length)
        x = gap
        pos = {}
        for col, total in zip(cols, heights):
            y = rng.choice([0, (height-total)//2, height-total])
            d = rng.choice((3, 1))
            for k in col:
                vs = self.variants[k]
                options = [q for q, e in enumerate(vs) if e.width == vs[0].width and e.ports and e.ports[0].direction == d]
                if not options:
                    return
                idx = rng.choice(options)
                pos[k] = x, y, idx
                y += vs[idx].length
            x += max(self.variants[k][0].width for k in col)+gap
        margin = max((v[0].width for v in self.variants.values() if v[0].metadata.get("external_ports")), default=0)
        margin += 1 + int(gap >= 4)
        # 单侧仓带，另一侧只留转弯通道。其余仓库可以嵌在短条带末端。
        top, bottom = (margin-1, max(1, gap-1)) if narrow else (margin, margin)
        return x, height+top+bottom, {k: (x, y+top, z) for k, (x, y, z) in pos.items()}
