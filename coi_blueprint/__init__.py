"""本地离线蓝图规划器的 Python 入口。"""

from .blueprint import Blueprint, Connection, Entity, Port
from .blueprint_code import BlueprintCodeError, BlobWriter, encode_blueprint
from .geometry import GeometryValidator, ValidationReport, validate_from_dict
from .layout import generate_from_dict, layout_plan
from .production import plan_from_dict

__all__ = [
    "__version__",
    "Blueprint",
    "Connection",
    "Entity",
    "Port",
    "BlueprintCodeError",
    "BlobWriter",
    "encode_blueprint",
    "GeometryValidator",
    "ValidationReport",
    "validate_from_dict",
    "generate_from_dict",
    "layout_plan",
    "plan_from_dict",
]
__version__ = "0.1.0"
