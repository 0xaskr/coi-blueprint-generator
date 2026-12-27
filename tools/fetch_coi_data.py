#!/usr/bin/env python3
"""下载一份固定提交的 COI 规则导出到被忽略的 local-data 目录。

该脚本只保存公开规则导出，不会读取 Steam、存档或游戏安装目录。
默认版本和提交与 docs/P0.md 中的本轮证据一致。若要更新数据，先改
``SOURCE_COMMIT`` 和 ``GAME_VERSION``，再重新核对来源和字段覆盖。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


GAME_VERSION = "0.8.9.0"
SOURCE_REPOSITORY = "https://github.com/joshrp/sextant"
SOURCE_COMMIT = "1e62af244c12d35278cb3a49b7a7ceda55eea0db"
RAW_FILES = (
    "contracts.json",
    "machines_and_buildings.json",
    "products.json",
    "recipe_migrations.json",
    "ship_upgrades.json",
    "storages.json",
    "terrain_materials.json",
    "transports.json",
    "vehicles.json",
)


def _download(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "coi-blueprint-generator"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def fetch(output: Path, force: bool = False) -> dict[str, Any]:
    raw = output / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, Any]] = []
    for name in RAW_FILES:
        destination = raw / name
        if destination.exists() and not force:
            data = destination.read_bytes()
        else:
            url = f"{SOURCE_REPOSITORY}/raw/{SOURCE_COMMIT}/data/raw/{name}"
            data = _download(url)
            temporary = destination.with_suffix(destination.suffix + ".part")
            temporary.write_bytes(data)
            temporary.replace(destination)
        try:
            parsed = json.loads(data)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"下载结果不是 JSON: {name}") from exc
        files.append({
            "path": f"raw/{name}",
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "game_version": parsed.get("game_version"),
        })

    manifest = {
        "game_version": GAME_VERSION,
        "source": {
            "repository": SOURCE_REPOSITORY,
            "commit": SOURCE_COMMIT,
            "raw_path": "data/raw",
            "retrieved_at": date.today().isoformat(),
            "license": "Source repository is GPL-3.0; raw export terms are not separately stated",
        },
        "status": "community_export_unverified_against_local_game",
        "known_gaps": [
            "This is not an export from a local game installation.",
            "The export does not include the technology unlock graph.",
            "The export does not include building port offsets, orientation or collision rules.",
        ],
        "files": files,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载固定版本的 COI 规则导出")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("local-data") / "coi" / GAME_VERSION,
        help="版本目录，默认 local-data/coi/0.8.9.0",
    )
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 raw 文件")
    args = parser.parse_args(argv)
    try:
        manifest = fetch(args.output, args.force)
    except (OSError, RuntimeError, urllib.error.URLError) as exc:
        print(f"下载 COI 规则包失败: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "output": str(args.output),
        "game_version": manifest["game_version"],
        "source_commit": manifest["source"]["commit"],
        "files": len(manifest["files"]),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
