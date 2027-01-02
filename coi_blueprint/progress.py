"""只读 COI 本地存档。游戏接口提供当前局和时钟，科技按已落盘的研究列表同步。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import gzip
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import struct
import subprocess
from time import time_ns
import zlib

from .prototypes import locked_prototypes

# 仅在已核验的存档格式上读取限定字段。绝不加载存档指定的类型或执行其内容。
VERSIONS = {345: (633, "0.8.8d"), 363: (640, "0.8.9")}
MAX_SIZE = 256 << 20
END_TYPE = b"PublicKeyToken=null]]"


def _check(ok):
    if not ok:
        raise ValueError("存档数据不完整，或研究记录格式不受支持")


class _Cursor:
    def __init__(self, data: bytes, pos=0):
        self.data, self.pos = data, pos

    def number(self) -> int:
        value = 0
        # 原版的 64 位变长整数在第九字节使用全部八位。
        for shift in range(0, 63, 7):
            _check(self.pos < len(self.data))
            n = self.data[self.pos]
            self.pos += 1
            if n < 128 or shift == 56:
                return value | (n << shift)
            value |= (n & 127) << shift
        raise ValueError("整数越界")

    def signed(self) -> int:
        n = self.number()
        return (n >> 1) ^ -(n & 1)

    def skip(self, count):
        for _ in range(count):
            self.number()

    def string(self, limit=4096):
        size = self.number()
        start = self.pos
        self.pos += size
        _check(size <= limit and self.pos <= len(self.data))
        return self.data[start:self.pos].decode("utf-8")


def _uint(n):
    return bytes([n]) if n < 128 else bytes([(n & 127) | 128]) + _uint(n >> 7)


def _type(data, name):
    marker = name + b", Mafi.Core, Version="
    start = data.index(marker)
    _check(start > 0)
    size = data[start-1]
    _check(0 < size < 128 and data[start:start+size].endswith(b"PublicKeyToken=null"))
    return _Cursor(data, start + size)


@dataclass(frozen=True)
class SaveInfo:
    game: str
    tick: int
    version: str
    total: int
    completed: int


def _metadata(data: bytes, version: int) -> SaveInfo:
    _check(data.startswith(b"sepyTdoM"))
    r = _type(data, b"Mafi.Core.SaveGame.GameSaveInfo")
    build, days = r.number(), r.signed()
    r.number()  # 字符串表序号
    label = r.string(32)
    _check((build, label) == VERSIONS[version])
    r.skip(3)  # demo, sandbox, launch count
    for _ in range(2):  # 地图名和备注
        if r.number():
            r.string(65536)
    r.signed()  # population
    total, completed = r.signed(), r.signed()
    _check(0 < completed <= total <= 4096)

    # 当前模拟步及 GameId 分别位于事件和命令队列的序列化记录中。
    queue = data.index(b"Mafi.Collections.Queueue`1[[Mafi.Core.Input.IInputCommand,")
    requests = data.rindex(b"Mafi.Core.Entities.Static.Layout.LayoutEntityAddRequest,", 0, queue)
    r.pos = data.index(END_TYPE, requests, queue) + len(END_TYPE)
    r.skip(8)
    tick = r.signed()
    r.skip(2)
    _check(r.string(64) == "Mafi.Event" and 0 <= tick and days >= 0)
    r.pos = data.index(END_TYPE, queue) + len(END_TYPE)
    r.skip(12)
    game_id = r.signed()
    _check(game_id != 0)
    return SaveInfo(str(game_id), tick, label, total, completed)


def _research(data: bytes, info: SaveInfo) -> tuple[tuple[str, ...], str | None]:
    """交叉核对节点状态、研究次数、管理器已完成列表以及存档摘要四处记录。"""
    r = _type(data, b"Mafi.Core.Research.ResearchNode")
    size = r.number()
    _check(info.total <= size <= 4096)
    first, node_type = r.number(), r.number()
    for offset in range(1, size):
        _check(r.number() == first + offset and r.number() == node_type)
    current = r.number()
    _check(current in (0, 1))
    current_id = r.number() if current else None
    r = _type(data, b"Mafi.Core.Research.ResearchNodeProto")
    # 第一项新建原型类型。逆读它紧邻的对象号和类型号，避免假定固定对象编号。
    end = data.index(b"Mafi.Core.Research.ResearchNodeProto,") - 1
    start = end
    for _ in range(2):
        _check(start > 0)
        start -= 1
        while start > 0 and data[start-1] >= 128:
            start -= 1
    header = _Cursor(data, start)
    root, proto_type = header.number(), header.number()
    _check(header.pos == end and root > 0)
    names = {root: r.string(256)}
    tag = _uint(proto_type)
    # DLC 节点可在另一批声明，旧存档也可能在节点记录内才首次声明。
    declaration = re.compile(re.escape(tag) + rb".Research[A-Za-z0-9_]+", re.DOTALL)
    for match in declaration.finditer(data, r.pos):
        start = match.start() - 1
        while start > 0 and data[start-1] >= 128:
            start -= 1
        cursor = _Cursor(data, start)
        ref = cursor.number()
        if cursor.pos != match.start() or ref <= root:
            continue
        cursor.number()
        name = cursor.string(127)
        if re.fullmatch(r"Research\w+", name):
            _check(ref not in names)
            names[ref] = name

    # 每个节点的保存顺序为原型引用、State、StepsDone、TimesResearched。
    # 连续三个引用定位记录首部，再逐条核对整个数组和紧随其后的已完成列表。
    pattern = b"".join(re.escape(_uint(root+i)) + rb"[\x00\x02\x04].{2,14}?" for i in range(3))
    starts = re.finditer(pattern, data, re.DOTALL)
    match = next(starts, None)
    _check(match and next(starts, None) is None)
    r.pos = match.start()
    states, researching, seen = {}, None, set()
    finished = 0
    for i in range(size):
        ref = r.number()
        name = names.get(ref)
        _check(name and name not in seen)
        seen.add(name)
        if data.startswith(tag + bytes([len(name)]) + name.encode(), r.pos):
            r.skip(1)
            r.string(256)
        state, steps, times = r.signed(), r.signed(), r.signed()
        _check(state in (0, 1, 2) and steps >= 0 and times >= 0 and (state != 1 or times > 0))
        finished += state == 1
        if times:
            states[first+i] = name
        if state == 2:
            _check(current_id == first+i)
            researching = name
    _check(bool(current) == bool(researching))
    count = r.number()
    r.number()
    # 可重复研究已有生效次数，仍可回到未完成状态。摘要只计已完成状态。
    _check(finished == info.completed and count == len(states))
    _check(r.number() == node_type and r.number() >= count)
    _check({r.number() for _ in range(count)} == states.keys())
    return tuple(states.values()), researching


@dataclass(frozen=True)
class _File:
    path: Path
    modified: int
    length: int

    @property
    def key(self):
        return sha256(f"{self.path}:{self.modified}:{self.length}".encode()).hexdigest()[:24]


def _read(file: _File, *, full: bool):
    with file.path.open("rb") as stream:
        magic, version, parts, compressed, _, size = struct.unpack("<8sIIQIQ4x", stream.read(40))
        _check(magic == b"evaSiFaM" and version in VERSIONS and parts == 1)
        _check(0 < compressed == file.length - 40 <= MAX_SIZE and 0 < size <= MAX_SIZE)
        with gzip.GzipFile(fileobj=stream) as source:
            data = source.read(size+1 if full else min(size, 1 << 20))
        _check(not full or len(data) == size)
    _check(file.path.stat().st_mtime_ns == file.modified)
    return data, version


FORMAT_ERRORS = (ValueError, EOFError, zlib.error, struct.error)


@lru_cache(maxsize=256)
def _index(file) -> SaveInfo | None:
    try:
        data, version = _read(file, full=False)
        return _metadata(data, version)
    except FORMAT_ERRORS:
        # 未支持的旧版和正在写入的文件不列入候选。文件变更后会重新建索引。
        return None


@lru_cache(maxsize=16)
def _completed(file):
    data, version = _read(file, full=True)
    return _research(data, _metadata(data, version))


@lru_cache(maxsize=1)
def save_directory() -> Path:
    if override := os.getenv("COI_SAVE_DIR"):
        return Path(override)
    if os.name == "nt":
        return Path(os.environ["APPDATA"])/"Captain of Industry"/"Saves"
    if os.getenv("WSL_DISTRO_NAME"):
        # 从 Windows 取得当前用户的实际 AppData。浏览器不能提供路径或命令。
        path = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $env:APPDATA"],
            timeout=5, text=True, encoding="utf-8").strip()
        root = subprocess.check_output(["wslpath", "-u", path], text=True, timeout=3).strip()
        return Path(root)/"Captain of Industry"/"Saves"
    raise ValueError("请在本机设置 COI_SAVE_DIR 指向游戏的 Saves 目录")


def _game_info():
    """固定回环地址和只读路由。禁止代理、重定向和游戏指令。"""
    port = int(os.getenv("COI_WEB_PORT", "3073"))
    if not 1 <= port <= 65535:
        raise ValueError("COI_WEB_PORT 无效")
    if os.name != "nt" and os.getenv("WSL_DISTRO_NAME"):
        raw = subprocess.check_output(
            ["curl.exe", "--disable", "--silent", "--fail", "--max-time", "2", "--max-filesize", "4096",
             "--noproxy", "*", f"http://127.0.0.1:{port}/api/v1/game-info"],
            timeout=4, stderr=subprocess.DEVNULL)
    else:
        conn = HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/api/v1/game-info")
            response = conn.getresponse()
            _check(response.status == 200)
            raw = response.read(4097)
        finally:
            conn.close()
    _check(len(raw) <= 4096)
    value = json.loads(raw)
    _check(isinstance(value, dict)
           and all(isinstance(value.get(k), str) and re.fullmatch(r"-?\d{1,20}", value[k])
                   for k in ("gameId", "sessionId"))
           and isinstance(value.get("date"), str) and re.fullmatch(r"\d+-\d+-\d+", value["date"])
           and type(value.get("tick")) is int and value["tick"] >= 0 and type(value.get("isPaused")) is bool)
    return value


def _files(root):
    if not root.is_dir():
        raise ValueError("未找到 COI 存档目录，请先在游戏中保存")
    root = root.resolve()
    candidates = []
    for folder in root.iterdir():
        try:
            if not folder.is_dir() or folder.resolve().parent != root or folder.is_symlink():
                continue
            paths = list(folder.glob("*.save"))
        except (OSError, RuntimeError):
            continue
        for path in paths:
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                candidates.append(_File(path, stat.st_mtime_ns, stat.st_size))
            except OSError:
                continue
    return sorted(candidates, key=lambda f: f.modified, reverse=True)


@lru_cache(maxsize=4)
def _other_branch(game_id, session_id) -> set[str]:
    # 同一局每次加载都会更换 sessionId。记录本次会话中已经观察到的未来存盘，
    # 即使时钟后来追上旧分支，也要等新存盘。覆盖同名存档会产生新 key。
    return set()


def _choose(index, game, key, observed_at):
    if key:
        return next(((file, info) for file, info in index if file.key == key), None)
    excluded = _other_branch(game["gameId"], game["sessionId"])
    best = None
    for file, info in index:
        if info.game != game["gameId"] or file.key in excluded:
            continue
        if info.tick > game["tick"]:
            # 读取时钟后才写完的自动存档可能属于正在运行的对局，下一轮再核对。
            if file.modified < observed_at:
                excluded.add(file.key)
            continue
        if not best or info.tick > best[1].tick:
            best = file, info
    return best


def read_progress(snapshot: dict, key: str | None = None, *, current_only: bool = False) -> dict:
    observed_at = time_ns()
    try:
        game = _game_info()
    except (OSError, ValueError, HTTPException, subprocess.SubprocessError):
        game = None
    disconnected = "未连接本机游戏。请确认已进入游戏并开启 Web API。"
    if current_only:
        # 工作台默认轮询。游戏离线时不扫描目录，也不向页面发送其他存档的名称。
        if not game:
            return {"warning": disconnected}
        key = None
    index = []
    for file in _files(save_directory()):
        try:
            if info := _index(file):
                index.append((file, info))
        except OSError:
            # Windows 保存期间的共享冲突可能不改变时间戳，不能把失败放进索引缓存。
            continue
    result = {}
    if not current_only:
        result["saves"] = [{"key": f.key, "name": f"{f.path.parent.name} / {f.path.stem}",
                            "modified": f.modified//1_000_000} for f, _ in index]
    if game:
        result["live"] = {"date": game["date"], "tick": game["tick"], "paused": game["isPaused"]}
    elif not key:
        return dict(result, warning=disconnected)
    try:
        selected = _choose(index, game, key, observed_at)
        if not selected:
            return dict(result, warning="未找到当前进度可用的存档，请在游戏中保存后刷新。" if not key else "该存档已变更，请重新选择。")
        file, info = selected
        completed, current = _completed(file)
        known = {node["id"] for node in snapshot["research"]}
        ids = sorted(known.intersection(completed))
        locked_prototypes(snapshot, frozenset(ids))
    except (OSError, *FORMAT_ERRORS):
        return dict(result, warning="无法核对存档、科技或前置关系，已保留原进度。支持 0.8.8d 和 0.8.9 原版存档。")
    return dict(result, save={
        "key": file.key, "world": file.path.parent.name, "name": file.path.stem,
        "tick": info.tick, "version": info.version, "modified": file.modified//1_000_000,
        "completed": info.completed, "total": info.total, "current": current,
        "completed_tech": ids, "unmapped": len(completed)-len(ids),
    })
