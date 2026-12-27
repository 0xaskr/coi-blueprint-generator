#!/usr/bin/env python3
"""把 CaptainArchitect 的本地图标复制到被忽略的 COI 版本目录。

图标是游戏资产的本地缓存，不会进入公开仓库。脚本默认从固定的
CaptainArchitect 提交下载源码压缩包，也可以用 ``--source-dir`` 指向用户
已有的工作树。复制完成后会生成映射和哈希清单，便于核对版本风险。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any


GAME_VERSION = "0.8.9.0"
SOURCE_REPOSITORY = "https://github.com/Raph42/CaptainArchitect"
SOURCE_COMMIT = "21966e43c396bab25f015d664d272364ed505473"
SOURCE_GAME_VERSION = "0.8.8"


def _download_archive(directory: Path) -> Path:
    url = f"{SOURCE_REPOSITORY}/archive/{SOURCE_COMMIT}.zip"
    request = urllib.request.Request(url, headers={"User-Agent": "coi-blueprint-generator"})
    archive = directory / "captainarchitect.zip"
    with urllib.request.urlopen(request, timeout=120) as response:
        archive.write_bytes(response.read())
    with zipfile.ZipFile(archive) as source_zip:
        source_zip.extractall(directory / "source")
    roots = list((directory / "source").glob("*/wwwroot/images"))
    if not roots:
        raise RuntimeError("CaptainArchitect 压缩包中没有 wwwroot/images")
    return roots[0]


def _source_images(source_dir: Path | None, temporary: Path) -> Path:
    if source_dir is None:
        return _download_archive(temporary)
    candidate = source_dir / "wwwroot" / "images"
    if candidate.is_dir():
        return candidate
    if source_dir.is_dir() and (source_dir / "resources").is_dir():
        return source_dir
    raise RuntimeError(f"找不到 CaptainArchitect 图标目录: {candidate}")


def _raw_products(version_dir: Path) -> list[dict[str, Any]]:
    path = version_dir / "raw" / "products.json"
    if not path.is_file():
        return []
    value = json.loads(path.read_text(encoding="utf-8"))
    return [row for row in value.get("products", []) if isinstance(row, dict)]


def _raw_machines(version_dir: Path) -> list[dict[str, Any]]:
    path = version_dir / "raw" / "machines_and_buildings.json"
    if not path.is_file():
        return []
    value = json.loads(path.read_text(encoding="utf-8"))
    return [row for row in value.get("machines_and_buildings", []) if isinstance(row, dict)]


def _key(value: Any, fallback: str) -> str:
    text = str(value or "").strip()
    return Path(text).stem if text else fallback


def _files(directory: Path) -> dict[str, Path]:
    return {
        path.stem.casefold(): path
        for path in directory.glob("*")
        if path.is_file() and path.suffix.casefold() in {".png", ".svg", ".webp"}
    }


def _copy_directory(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for path in source.glob("*"):
        if path.is_file() and path.suffix.casefold() in {".png", ".svg", ".webp"}:
            shutil.copy2(path, destination / path.name)


def fetch(version_dir: Path, source_dir: Path | None = None, force: bool = False) -> dict[str, Any]:
    icons_dir = version_dir / "icons"
    if icons_dir.exists() and not force:
        raise RuntimeError(f"图标目录已存在，使用 --force 覆盖: {icons_dir}")
    with tempfile.TemporaryDirectory(prefix="coi-icons-") as temporary_name:
        images = _source_images(source_dir, Path(temporary_name))
        if force and icons_dir.exists():
            shutil.rmtree(icons_dir)
        _copy_directory(images / "resources", icons_dir / "products")
        _copy_directory(images / "buildings", icons_dir / "machines")

    lookup = {
        "products": _files(icons_dir / "products"),
        "machines": _files(icons_dir / "machines"),
    }
    mappings: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []

    def map_rows(kind: str, rows: list[dict[str, Any]], id_field: str) -> None:
        for row in rows:
            item_id = str(row.get(id_field, "")).strip()
            if not item_id:
                continue
            fallback = item_id.removeprefix("Product_") if kind == "products" else item_id
            key = _key(row.get("icon_path"), _key(row.get("icon"), fallback))
            path = lookup[kind].get(key.casefold())
            if path is None:
                missing.append({"kind": kind, "id": item_id, "key": key})
                continue
            data = path.read_bytes()
            mappings.append({
                "kind": kind,
                "id": item_id,
                "key": key,
                "path": f"{kind}/{path.name}",
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            })

    map_rows("products", _raw_products(version_dir), "id")
    map_rows("machines", _raw_machines(version_dir), "id")
    manifest = {
        "target_game_version": GAME_VERSION,
        "source_game_version": SOURCE_GAME_VERSION,
        "source": {
            "repository": SOURCE_REPOSITORY,
            "commit": SOURCE_COMMIT,
            "path": "wwwroot/images",
            "license": "CaptainArchitect code is MIT; game assets, data, names and artwork belong to Mafi Games",
        },
        "status": "local_game_assets_unverified_against_target_rule_package",
        "known_risks": [
            "Icons were extracted from a 0.8.8 CaptainArchitect data set and are paired with a 0.8.9.0 rule package.",
            "Missing or changed assets fall back to the built-in vector icon.",
            "The assets remain in ignored local-data and must not be committed or published.",
        ],
        "files": mappings,
        "missing": missing,
        "counts": {
            "copied_products": len(list((icons_dir / "products").glob("*"))),
            "copied_machines": len(list((icons_dir / "machines").glob("*"))),
            "mapped_products": sum(row["kind"] == "products" for row in mappings),
            "mapped_machines": sum(row["kind"] == "machines" for row in mappings),
        },
    }
    (icons_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="复制 COI 本地图标到版本化 local-data 目录")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("local-data") / "coi" / GAME_VERSION,
        help="规则包版本目录，默认 local-data/coi/0.8.9.0",
    )
    parser.add_argument("--source-dir", type=Path, help="CaptainArchitect 工作树或 wwwroot/images 目录")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的图标目录")
    args = parser.parse_args(argv)
    try:
        manifest = fetch(args.output, args.source_dir, args.force)
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError, urllib.error.URLError) as exc:
        print(f"下载 COI 图标失败: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"output": str(args.output / "icons"), "counts": manifest["counts"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
