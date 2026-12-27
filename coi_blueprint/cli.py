"""命令行入口。

CLI 只负责文件、参数和 JSON 边界，生产求解与几何校验由核心模块完成。
这样网页或其他调用方可以复用同一组字典输入，不需要复制业务逻辑。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable


class CliError(Exception):
    """用户输入或核心返回值无法处理。"""


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _jsonable(value.to_dict())
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return _jsonable(vars(value))
    return value


def _read_json(path: str) -> dict[str, Any]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
        value = json.loads(raw)
    except FileNotFoundError as exc:
        raise CliError(f"找不到输入文件: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CliError(f"JSON 格式错误 {path}:{exc.lineno}:{exc.colno}: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise CliError(f"输入文件必须是 JSON 对象: {path}")
    return value


def _read_request(path: str, data_dir: str | None = None) -> dict[str, Any]:
    value = _read_json(path)
    if data_dir:
        value["data_dir"] = data_dir
    return value


def _resolve_callable(module_name: str, names: tuple[str, ...]) -> Callable[..., Any]:
    try:
        module = __import__(f"coi_blueprint.{module_name}", fromlist=list(names))
    except ImportError as exc:
        raise CliError(f"核心模块不可用: coi_blueprint.{module_name}: {exc}") from exc
    for name in names:
        function = getattr(module, name, None)
        if callable(function):
            return function
    raise CliError(
        f"核心模块 {module_name} 没有可用入口，期望其中之一: {', '.join(names)}"
    )


def _plan(request: dict[str, Any]) -> Any:
    function = _resolve_callable("production", ("plan_from_dict", "plan", "solve"))
    try:
        return function(request)
    except (ValueError, TypeError, KeyError) as exc:
        raise CliError(f"规划请求无效: {exc}") from exc


def _validate(blueprint: dict[str, Any]) -> Any:
    try:
        # 允许核心直接提供字典入口。标准实现同时保留类型化的
        # Blueprint/GeometryValidator API，CLI 在这里完成边界转换。
        try:
            function = _resolve_callable(
                "geometry", ("validate_from_dict", "validate_blueprint")
            )
        except CliError:
            module = __import__("coi_blueprint.geometry", fromlist=["GeometryValidator"])
            blueprint_module = __import__(
                "coi_blueprint.blueprint", fromlist=["Blueprint"]
            )
            model = getattr(blueprint_module, "Blueprint", None)
            validator_type = getattr(module, "GeometryValidator", None)
            if model is None or validator_type is None:
                raise CliError(
                    "几何模块没有 validate_from_dict，也没有 Blueprint 与 GeometryValidator"
                )
            from_dict = getattr(model, "from_dict", None)
            if not callable(from_dict):
                raise CliError("Blueprint 没有 from_dict 方法，无法读取 JSON 蓝图")
            value = from_dict(blueprint)
            validator = validator_type()
            function = getattr(validator, "validate", None)
            if not callable(function):
                raise CliError("GeometryValidator 没有 validate 方法")
            return function(value)
        return function(blueprint)
    except (ValueError, TypeError, KeyError) as exc:
        raise CliError(f"蓝图输入无效: {exc}") from exc


def _generate(request: dict[str, Any]) -> Any:
    function = _resolve_callable("layout", ("generate_from_dict",))
    try:
        return function(request)
    except (ValueError, TypeError, KeyError) as exc:
        raise CliError(f"蓝图生成请求无效: {exc}") from exc


def _write_output(value: Any, output: str | None) -> None:
    text = json.dumps(_jsonable(value), ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        Path(output).write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coi-blueprint",
        description="Captain of Industry 本地离线蓝图规划与校验工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan_parser = subparsers.add_parser("plan", help="根据 JSON 请求生成生产方案")
    plan_parser.add_argument("request", help="规划请求 JSON 文件")
    plan_parser.add_argument("--data-dir", help="覆盖请求中的 COI raw 规则包目录")
    plan_parser.add_argument("-o", "--output", help="输出 JSON 文件，默认写入标准输出")

    validate_parser = subparsers.add_parser("validate", help="校验内部蓝图 JSON")
    validate_parser.add_argument("blueprint", help="蓝图 JSON 文件")
    validate_parser.add_argument("-o", "--output", help="输出 JSON 文件，默认写入标准输出")
    generate_parser = subparsers.add_parser("generate", help="规划并生成内部蓝图及 COI 游戏蓝图码")
    generate_parser.add_argument("request", help="规划请求 JSON 文件")
    generate_parser.add_argument("--data-dir", help="覆盖请求中的 COI raw 规则包目录")
    generate_parser.add_argument("-o", "--output", help="输出 JSON 文件，默认写入标准输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            result = _plan(_read_request(args.request, args.data_dir))
        elif args.command == "validate":
            result = _validate(_read_json(args.blueprint))
        elif args.command == "generate":
            result = _generate(_read_request(args.request, args.data_dir))
        else:
            parser.error(f"未知命令: {args.command}")
            return 2
        _write_output(result, args.output)
        result_dict = _jsonable(result)
        if isinstance(result_dict, dict) and (
            result_dict.get("valid") is False
            or isinstance(result_dict.get("plan"), dict) and result_dict["plan"].get("valid") is False
            or isinstance(result_dict.get("report"), dict) and result_dict["report"].get("valid") is False
        ):
            return 1
        return 0
    except CliError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
