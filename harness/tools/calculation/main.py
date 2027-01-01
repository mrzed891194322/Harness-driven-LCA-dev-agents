"""Offline arithmetic with optional run-scoped, immutable calculation receipts."""

from __future__ import annotations

import ast
import asyncio
import json
import operator
import os
import re
import secrets
import tempfile
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import mcp.types as types
from jsonschema import Draft202012Validator
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

# Multipliers relative to a common unit within each dimension, never across them.
_GROUPS = (
    {
        "µg": "1e-9",
        "μg": "1e-9",
        "ug": "1e-9",
        "mg": "1e-6",
        "g": "0.001",
        "kg": "1",
        "t": "1000",
    },
    {"mL": "1e-6", "L": "0.001", "m3": "1", "m³": "1"},
    {
        "J": "1",
        "kJ": "1e3",
        "MJ": "1e6",
        "GJ": "1e9",
        "Wh": "3600",
        "kWh": "3.6e6",
        "MWh": "3.6e9",
    },
    {"W": "1", "kW": "1e3", "MW": "1e6"},
    {"s": "1", "min": "60", "h": "3600", "d": "86400"},
    {"mmol": "0.001", "mol": "1", "kmol": "1000"},
    {"mm": "0.001", "cm": "0.01", "m": "1", "km": "1000"},
    {
        f"{mass}{separator}km": factor
        for mass, factor in (("kg", "1"), ("t", "1000"))
        for separator in ("", "*", "·", "⋅", "×", " ")
    },
    {"1": "1", "%": "0.01"},
)
_UNITS = {
    unit: (idx, factor)
    for idx, group in enumerate(_GROUPS)
    for unit, factor in group.items()
}
_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


class CalculationError(ValueError):
    """Only expose our own validation messages to clients."""

    def __init__(self, message: str, *, topic: str | None = None):
        super().__init__(message)
        self.topic = topic


def _number(value: object) -> Fraction:
    text = str(value)
    if len(text) > 40 or not re.fullmatch(
        r"(?:[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+))(?:[eE][+-]?[0-9]{1,3})?", text
    ):
        raise CalculationError("请使用长度不超过 40 的有限十进制数。")
    number = Decimal(text)
    if abs(number.adjusted()) > 100:
        raise CalculationError("数值超出支持的数量级。")
    return Fraction(number)


def _evaluate(expression: str, variables: dict[str, Fraction]) -> tuple[Fraction, bool]:
    """Walk only the numeric subset of the syntax tree. Never execute user code."""
    if not re.fullmatch(r"[A-Za-z0-9_ .()+*/-]+", expression):
        raise CalculationError(
            "表达式仅支持变量、十进制数、括号和 + - * /。", topic="evaluate"
        )
    try:
        node = ast.parse(expression, mode="eval").body
    except (ValueError, SyntaxError, RecursionError):
        raise CalculationError("请检查括号和变量名，变量用 a、x_1 等，不能含点号或中文。") from None
    if sum(1 for _ in ast.walk(node)) > 192:
        raise CalculationError("表达式过长，请分步计算。")
    used = set()

    def visit(n: ast.expr) -> Fraction:
        if isinstance(n, ast.Constant):
            # Read the decimal literal itself, without a binary float round trip.
            return _number(ast.get_source_segment(expression, n))
        if isinstance(n, ast.Name):
            if n.id not in variables:
                raise CalculationError(
                    f"缺少变量 {n.id}，请用 values 或 inputs 提供。", topic="variables"
                )
            used.add(n.id)
            return variables[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            value = visit(n.operand)
            return -value if isinstance(n.op, ast.USub) else value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPERATORS:
            value = _OPERATORS[type(n.op)](visit(n.left), visit(n.right))
            if max(value.numerator.bit_length(), value.denominator.bit_length()) > 4096:
                raise CalculationError("中间结果超出预算，请分步计算。")
            return value
        raise CalculationError("只允许变量、十进制数、括号和 + - * /。")

    result = visit(node)
    if used and (extra := variables.keys() - used):
        raise CalculationError(
            "公式未使用变量 "
            + ", ".join(sorted(extra))
            + "。请删去多余变量或改用变量名列式。",
            topic="variables",
        )
    return result, bool(used)


_ID = r"calc_[a-f0-9]{24}"
_MAX_BYTES = 16 * 1024


def _directory() -> Path | None:
    raw = os.environ.get("LCA_CALC_DIR")
    if raw is None:
        return None
    root = Path(raw)
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise CalculationError("本轮计算目录不可用，请检查宿主配置。")
    return root


def _save(root: Path, key: str, payload: bytes) -> None:
    # Publish a complete file with no replace, even across concurrent servers.
    tmp = tempfile.NamedTemporaryFile(dir=root, delete=False)
    try:
        with tmp:
            tmp.write(payload)
        os.link(tmp.name, root / f"{key}.json")
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _quantity(value: Fraction) -> int | float:
    return int(value) if value.denominator == 1 else float(value)


def _precision(value: Fraction, places: int | None) -> dict:
    if value and not Fraction(1, 10**100) <= abs(value) <= 10**100:
        raise CalculationError("结果超出支持的数量级。")
    with localcontext(Context(prec=34)):
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return {
        "exact": str(value),
        "decimal": str(decimal),
        "places": places,
        "quantity": _quantity(value),
        **(
            {"rounded_quantity": _quantity(round(value, places))}
            if places is not None
            else {}
        ),
    }


def read_record(root: Path | None, key: str) -> dict:
    """Check the stored fraction and both numeric projections before adopting a result."""
    if root is None or not isinstance(key, str) or not re.fullmatch(_ID, key):
        raise CalculationError("请引用本轮已有的 calculation_id。")
    path = root / f"{key}.json"
    try:
        if (
            path.resolve() != path
            or not path.is_file()
            or path.stat().st_size > _MAX_BYTES
        ):
            raise ValueError
        record = json.loads(path.read_bytes())
        if (
            record["calculation_id"] != key
            or record["ok"] is not True
            or not isinstance(record["formula"], str)
            or not isinstance(record["inputs"], list)
            or any(
                not isinstance(i, dict)
                or type(i.get("quantity")) not in (int, float)
                or not isinstance(i.get("unit"), str)
                or not i["unit"].strip()
                for i in record["inputs"]
            )
            or type(record["quantity"]) not in (int, float)
            or (
                "rounded_quantity" in record
                and type(record["rounded_quantity"]) not in (int, float)
            )
        ):
            raise ValueError
        if not re.fullmatch(
            r"-?[0-9]{1,1234}(?:/[1-9][0-9]{0,1233})?", record["exact"]
        ):
            raise ValueError
        value = Fraction(record["exact"])
        minimal = not {"decimal", "places", "rounded_quantity"}.intersection(record)
        places = None if minimal else record["places"]
        if places is not None and (type(places) is not int or not 0 <= places <= 12):
            raise ValueError
        if places is None and "rounded_quantity" in record:
            raise ValueError
        if not isinstance(record["unit"], str) or not record["unit"].strip():
            raise ValueError
        expected = _precision(value, places)
        # A minimal node receipt has no display fields. Its quantity must
        # still be the full numeric projection of the stored fraction.
        if minimal:
            del expected["places"], expected["decimal"]
        # Older runs stored a rounded quantity. Reuse their exact fraction only
        # if the original receipt passes its original consistency check.
        if places is not None and "rounded_quantity" not in record:
            expected["quantity"] = expected.pop("rounded_quantity")
        if any(record[k] != v for k, v in expected.items()):
            raise ValueError
        return record
    except (OSError, KeyError, ValueError, TypeError, RecursionError, RuntimeError):
        raise CalculationError(
            "未找到本轮有效计算回执，请核对 calculation_id。"
        ) from None


def _read(root: Path | None, key: str) -> tuple[Fraction, str]:
    record = read_record(root, key)
    return Fraction(record["exact"]), record["unit"]


def _arguments(
    args: dict, root: Path | None
) -> tuple[list[dict], dict[str, Fraction], int | None]:
    if "values" in args and "inputs" in args:
        raise CalculationError("values 和 inputs 只选一种。", topic="variables")
    items = args.get("inputs", []) or [
        {"name": k, "quantity": v, "unit": "1"}
        for k, v in args.get("values", {}).items()
    ]
    revision = None
    binding = os.environ.get("LCA_CALC_DRAFT")
    if root and binding and any("item_id" in i or "calculation_id" in i for i in items):
        from backend.lca.calculations import bind_inputs

        try:
            items, revision = bind_inputs(root, binding, items)
        except ValueError as exc:
            raise CalculationError(str(exc)) from None
        except (OSError, KeyError, TypeError):
            raise CalculationError("本轮引用行或计算回执不可用。") from None
    variables = {}
    inputs = []
    for idx, item in enumerate(items):
        name = item["name"]
        if name in variables:
            raise CalculationError(
                f"变量名 {name} 重复，请逐个命名。", topic="variables"
            )
        if (
            not binding
            and "calculation_id" not in item
            and ("quantity" not in item or "unit" not in item)
        ):
            hint = (
                "不支持按 item_id 取值；"
                if "item_id" in item
                else "缺少 quantity 与 unit；"
            )
            raise CalculationError(
                f"inputs[{idx}] ({name}) 当前节点无前景主稿，{hint}"
                f'请直接传 {{"name": "{name}", "quantity": 数值, "unit": "单位", "ref": "S1#L2"}} '
                "或引用本轮 calculation_id。"
            )
        if "calculation_id" in item:
            value, unit = _read(root, item["calculation_id"])
            # Also allow reusing the expanded inputs from a previous result.
            actual = {"quantity": _quantity(value), "unit": unit}
            if any(k in item and item[k] != v for k, v in actual.items()):
                raise CalculationError(
                    f"{name} 与原计算不一致，请只传 name、calculation_id 和可选 item_id。"
                )
            item = {**item, **actual}
        else:
            if "quantity" not in item or "unit" not in item:
                raise CalculationError("按行取值需要本轮前景主稿。")
            value = _number(item["quantity"])
        variables[name] = value
        inputs.append(item)
    return inputs, variables, revision


def converted(amount: Fraction, source: str, unit: str) -> tuple[Fraction, str]:
    """Use the same exact factors for unit conversion and source-bound entries."""
    if unit not in _UNITS:
        raise CalculationError("不支持目标单位，请保留原单位。")
    if source not in _UNITS:
        raise CalculationError("不支持引用行的单位。")
    group, factor = _UNITS[source]
    target_group, divisor = _UNITS[unit]
    if group != target_group:
        raise CalculationError(
            "不能跨量纲换算，请核实单位与换算依据。", topic="convert"
        )
    formula = f"value * {factor} / {divisor}"
    value = amount * Fraction(factor) / Fraction(divisor)
    return value, formula


def _calculate(name: str, args: dict, root: Path | None) -> dict:
    warning = None
    if name == "evaluate":
        formula = args["expression"].strip()
        inputs, variables, revision = _arguments(args, root)
        unit = args["unit"].strip()
        value, named = _evaluate(formula, variables)
        if not named and inputs:
            warning = "纯数字公式仅计算式内数字，未采用附带变量。需保留输入出处时，请在公式中使用变量名。"
            inputs = []
    else:
        if (
            not {"item_id", "calculation_id"}.intersection(args)
            and not {"quantity", "from_unit"} <= args.keys()
        ):
            raise CalculationError(
                "请传原数量和单位、前景行 item_id 或中间回执 calculation_id。"
            )
        item = {
            k: v for k, v in args.items() if k not in ("to_unit", "places", "from_unit")
        }
        if "from_unit" in args:
            item["unit"] = args["from_unit"]
        inputs, variables, revision = _arguments(
            {"inputs": [{"name": "value", **item}]}, root
        )
        source, unit = inputs[0]["unit"], args["to_unit"]
        value, formula = converted(variables["value"], source, unit)

    if any("observation" in item and "item_id" in item for item in inputs):
        raise CalculationError("同行读数 observation 和跨行引用 item_id 只选一种。")
    places = args.get("places")
    if places is not None and type(places) is not int:
        raise CalculationError("places 应为 0 至 12 的整数。")
    return {
        "ok": True,
        "calculation_id": "calc_" + secrets.token_hex(12),
        "formula": formula,
        "inputs": inputs,
        "unit": unit,
        **({"source_revision": revision} if revision is not None and inputs else {}),
        **_precision(value, places),
        **({"warning": warning} if warning else {}),
    }


_UNIT = {"type": "string", "minLength": 1, "maxLength": 40, "pattern": r"\S"}
_KNOWN = {"type": "string", "enum": sorted(_UNITS)}
_REF = {"type": "string", "minLength": 1, "maxLength": 160, "pattern": r"\S"}
_NAME = {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]{0,95}$"}
_INPUT = {
    "type": "object",
    "properties": {
        "name": _NAME,
        "item_id": _REF,
        "calculation_id": {"type": "string", "pattern": f"^{_ID}$"},
        "quantity": {"type": "number"},
        "unit": _UNIT,
        "ref": _REF,
        "observation": _REF,
    },
    "required": ["name"],
    "additionalProperties": False,
}


def _tool(name: str, description: str, required: list[str], **properties) -> types.Tool:
    return types.Tool(
        name=name,
        description=description,
        annotations=types.ToolAnnotations(
            read_only_hint=True, destructive_hint=False, open_world_hint=False
        ),
        input_schema={
            "type": "object",
            "properties": {
                **properties,
                "places": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 12,
                    "description": "可选。仅 rounded_quantity 按指定位数显示，写稿用 quantity，后续计算用 calculation_id。",
                },
            },
            "required": required,
            "additionalProperties": False,
        },
    )


TOOLS = {
    "evaluate": _tool(
        "evaluate",
        "用 + - * / 和括号计算，变量用 values 或 inputs，前景跨行传 {name,item_id}，中间步骤传 {name,calculation_id}，直接取值传 {name,quantity,unit}。裸数字按原式计算，填写 unit 不会自动换算。",
        ["expression", "unit"],
        expression={"type": "string", "minLength": 1, "maxLength": 512},
        inputs={"type": "array", "items": _INPUT, "maxItems": 32},
        values={
            "type": "object",
            "propertyNames": _NAME,
            "additionalProperties": {"type": "number"},
            "maxProperties": 32,
        },
        unit=_UNIT,
    ),
    "convert": _tool(
        "convert",
        "独立换算或验算同量纲数值。指定 to_unit，取值用 quantity 和 from_unit、前景行 item_id 或中间回执 calculation_id。",
        ["to_unit"],
        quantity={"type": "number"},
        from_unit=_KNOWN,
        to_unit=_KNOWN,
        ref=_REF,
        observation=_REF,
        item_id=_REF,
        calculation_id={"type": "string", "pattern": f"^{_ID}$"},
    ),
}


def _issue_record(root: Path, name: str, args: dict) -> dict:
    if not Draft202012Validator(TOOLS[name].input_schema).is_valid(args):
        if name == "convert":
            raise CalculationError(
                "当前单位不能自动换算，请核实单位与口径后用具名计算，或暂缓。"
            )
        raise CalculationError("请核对公式、具名输入、单位与参数类型。")
    if root.resolve() != root:
        raise CalculationError("本轮计算目录不可用。")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        result = _calculate(name, args, root)
    except ZeroDivisionError:
        raise CalculationError("分母为零，请检查输入值。") from None
    payload = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
    if len(payload) > _MAX_BYTES:
        raise CalculationError("输入记录过长。")
    _save(root, result["calculation_id"], payload)
    return result


def convert_record(root: Path, args: dict) -> dict:
    """Issue the same immutable receipt for an authorized host unit conversion."""
    return _issue_record(root, "convert", args)


def evaluate_record(root: Path, args: dict) -> dict:
    """Issue a run-local receipt for an authorized editor's calculation."""
    return _issue_record(root, "evaluate", args)


def call(name: str, args: dict) -> types.CallToolResult:
    try:
        if name not in TOOLS or not Draft202012Validator(
            TOOLS[name].input_schema
        ).is_valid(args):
            raise CalculationError("请核对参数类型、支持的单位、变量名和长度范围。")
        root = _directory()
        result = _calculate(name, args, root)
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        if len(payload) > _MAX_BYTES:
            raise CalculationError("输入记录过长，请分步计算。")
        if root is not None:
            _save(root, result["calculation_id"], payload)
    except (OSError, RuntimeError):
        result = {"ok": False, "error": "计算回执保存失败，请检查本轮目录。"}
    except UnicodeError:
        result = {"ok": False, "error": "输入文字编码无效。"}
    except ZeroDivisionError:
        result = {"ok": False, "error": "分母为零，请检查输入值。"}
    except CalculationError as exc:
        result = {"ok": False, "error": str(exc)}
        if exc.topic:
            result["help"] = {"tool": "calculation", "topic": exc.topic}
    return types.CallToolResult(
        is_error=not result["ok"],
        content=[
            types.TextContent(
                type="text",
                text=json.dumps(result, ensure_ascii=False, allow_nan=False),
            )
        ],
    )


async def serve() -> None:
    server = Server("calculation")

    async def list_tools(_req, _params):
        return types.ListToolsResult(tools=list(TOOLS.values()))

    async def call_tool(_req, params):
        return call(params.name, params.arguments or {})

    server.add_request_handler("tools/list", types.PaginatedRequestParams, list_tools)
    server.add_request_handler("tools/call", types.CallToolRequestParams, call_tool)
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(serve())
