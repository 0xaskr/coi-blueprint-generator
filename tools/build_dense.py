"""离线编译 C++17 布局搜索器，默认构建当前平台版本。"""

from __future__ import annotations

import argparse
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


SOURCE = Path(__file__).resolve().with_name("dense_tree.cpp")
BIN_DIR = SOURCE.parents[1] / "local-data" / "bin"


def _compiler(windows: bool) -> list[str]:
    if windows:
        # WSL 的普通 g++ 只生成 Linux 程序，不能把产物直接命名为 .exe。
        mingw = shutil.which("x86_64-w64-mingw32-g++")
        if not mingw and os.name == "nt":
            mingw = shutil.which("g++")
        if mingw:
            return [mingw, "-m64", "-static", "-s"]
    elif gpp := shutil.which("g++"):
        return [gpp]
    zig = shutil.which("zig")
    if zig:
        command = [zig]
    elif find_spec("ziglang"):
        command = [sys.executable, "-m", "ziglang"]
    else:
        compiler = "MinGW-w64 x64 g++" if windows else "g++"
        raise FileNotFoundError(f"未找到 {compiler}、Zig 或当前 Python 环境中的 ziglang")
    return command + ["c++"] + (["-s", "-target", "x86_64-windows-gnu"] if windows else [])


def build(directory: Path = BIN_DIR, *, windows: bool = False) -> Path:
    windows = windows or os.name == "nt"
    compiler = _compiler(windows)
    target = directory / ("dense_tree.exe" if windows else "dense_tree")
    directory.mkdir(parents=True, exist_ok=True)
    # 在目标文件系统内完成编译，失败时保留之前可用的搜索器。
    with TemporaryDirectory(dir=directory, prefix=".dense-") as temp:
        output = Path(temp) / target.name
        subprocess.run([*compiler, "-std=c++17", "-O3", "-DNDEBUG", str(SOURCE), "-o", str(output)], check=True)
        output.replace(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", action="store_true", help="生成 Windows x64 版本")
    parser.add_argument("--output-dir", type=Path, default=BIN_DIR, help="输出目录，默认 local-data/bin")
    args = parser.parse_args()
    try:
        print(build(args.output_dir, windows=args.windows))
    except (OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
