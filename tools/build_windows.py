"""在 WSL 中用官方嵌入版 Python 组装本机离线目录。规则和游戏图标仅供本机使用。"""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coi_blueprint.game_data import load_rule_package  # noqa: E402
from tools import build_dense  # noqa: E402

# https://www.python.org/downloads/release/python-31411/ · Windows embeddable package (64-bit)
RUNTIME_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"


def install_dense(dest: Path) -> None:
    accelerator = ROOT / "local-data" / "bin" / "dense_tree.exe"
    binaries = dest / "local-data" / "bin"
    if accelerator.is_file():
        binaries.mkdir(parents=True)
        shutil.copy2(accelerator, binaries)
    else:
        try:
            build_dense.build(binaries, windows=True)
        except (FileNotFoundError, subprocess.CalledProcessError) as error:
            print(f"警告，Windows 并行搜索器构建失败，{error}。本包将仅使用 Python 搜索，布局可能较大。"
                  "请在源码目录运行 python3 tools/build_dense.py --windows 后重新打包。", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path, help="python-3.14.11-embed-amd64.zip")
    parser.add_argument("output", type=Path, help="新建的 Windows 目录")
    parser.add_argument("--data-dir", type=Path, help="包含原型快照的本地规则包")
    args = parser.parse_args()
    if sha256(args.runtime.read_bytes()).hexdigest() != RUNTIME_SHA256:
        parser.error("请检查 Python 3.14.11 Windows x64 嵌入包的版本及 SHA-256")
    package = load_rule_package(args.data_dir)
    if not package.prototype_snapshot:
        parser.error("本地规则包缺少用于生成游戏码的 prototypes.json")
    dest = args.output.resolve()
    if dest.exists():
        parser.error("目标目录已存在，请选择新目录")
    runtime = dest / "runtime"
    runtime.mkdir(parents=True)
    with ZipFile(args.runtime) as archive:
        archive.extractall(runtime)
    (runtime / "python314._pth").write_bytes(b"python314.zip\r\n.\r\n..\r\n")
    shutil.copytree(ROOT / "coi_blueprint", dest / "coi_blueprint",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    install_dense(dest)
    raw = package.data_dir
    source = raw.parent if raw.name == "raw" else raw
    data = dest / "local-data" / "coi" / package.game_version
    (data / "raw").mkdir(parents=True)
    for name in ("machines_and_buildings.json", "products.json"):
        shutil.copy2(raw / name, data / "raw" / name)
    shutil.copy2(source / "prototypes.json", data)
    if (source / "manifest.json").exists():
        shutil.copy2(source / "manifest.json", data)
    if (source / "icons").is_dir():
        shutil.copytree(source / "icons", data / "icons")
    (dest / "COI.cmd").write_bytes(
        b'@echo off\r\npushd "%~dp0"\r\nruntime\\python.exe -m coi_blueprint.server --open\r\n'
        b'if errorlevel 1 pause\r\npopd\r\n'
    )
    print(dest / "COI.cmd")


if __name__ == "__main__":
    main()
