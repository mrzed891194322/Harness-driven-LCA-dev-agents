"""Local numeric tools. No file, network, model or project access."""

from __future__ import annotations

import ast
import asyncio
import json
import operator
import re
from decimal import Context, Decimal, localcontext
from fractions import Fraction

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


def _evaluate(expression: str, inputs: list[dict]) -> Fraction:
    """Walk only the numeric subset of the syntax tree. Never execute user code."""
    variables = {i["name"]: _number(i["quantity"]) for i in inputs}
    if len(variables) != len(inputs):
        raise CalculationError("变量名重复，请逐个命名。")
    if not re.fullmatch(r"[A-Za-z0-9_ .()+*/-]+", expression):
        raise CalculationError("表达式仅支持变量、十进制数、括号和 + - * /。")
    try:
        node = ast.parse(expression, mode="eval").body
    except (ValueError, SyntaxError, RecursionError):
        raise CalculationError("请检查表达式语法和括号。") from None
    if sum(1 for _ in ast.walk(node)) > 192:
        raise CalculationError("表达式过长，请分步计算。")
    used = set()

    def visit(n: ast.expr) -> Fraction:
        if isinstance(n, ast.Constant):
            # Read the decimal literal itself, without a binary float round trip.
            return _number(ast.get_source_segment(expression, n))
        if isinstance(n, ast.Name):
            if n.id not in variables:
                raise CalculationError(f"inputs 缺少变量 {n.id}。")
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
    if used != variables.keys():
        raise CalculationError("inputs 存在未参与运算的变量，请核对公式。")
    return result


def _calculate(name: str, args: dict) -> dict:
    if name == "evaluate":
        formula = args["expression"].strip()
        inputs = args.get("inputs", [])
        unit = args["unit"].strip()
        value = _evaluate(formula, inputs)
    else:
        source, unit = args["from_unit"], args["to_unit"]
        group, factor = _UNITS[source]
        target_group, divisor = _UNITS[unit]
        if group != target_group:
            raise CalculationError(
                "不能跨量纲换算。请核对单位，缺少密度或时长等依据时先补证。"
            )
        item = {"name": "value", "quantity": args["quantity"], "unit": source}
        for key in ("ref", "observation"):
            if key in args:
                item[key] = args[key]
        inputs = [item]
        formula = f"value * {factor} / {divisor}"
        value = _number(args["quantity"]) * Fraction(factor) / Fraction(divisor)

    places = args.get("places")
    if places is not None and type(places) is not int:
        raise CalculationError("places 应为 0 至 12 的整数。")
    if value and not Fraction(1, 10**100) <= abs(value) <= 10**100:
        raise CalculationError("结果超出支持的数量级。")
    with localcontext(Context(prec=34)):
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    rounded = round(value, places) if places is not None else value
    return {
        "ok": True,
        "formula": formula,
        "inputs": inputs,
        "decimal": str(decimal),
        "places": places,
        "quantity": int(rounded) if rounded.denominator == 1 else float(rounded),
        "unit": unit,
    }


_UNIT = {"type": "string", "minLength": 1, "maxLength": 40, "pattern": r"\S"}
_KNOWN = {"type": "string", "enum": sorted(_UNITS)}
_REF = {"type": "string", "minLength": 1, "maxLength": 160, "pattern": r"\S"}
_INPUT = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,31}$"},
        "quantity": {"type": "number"},
        "unit": _UNIT,
        "ref": _REF,
        "observation": _REF,
    },
    "required": ["name", "quantity", "unit"],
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
                    "description": "仅对最终 quantity 保留指定小数位，中点取偶。decimal 保留舍入前值（34 位有效数字）。",
                },
            },
            "required": required,
            "additionalProperties": False,
        },
    )


TOOLS = {
    "evaluate": _tool(
        "evaluate",
        "以 + - * / 和括号计算总量、基准缩放或差额，如 (a+b)*target/base。inputs 使用采用值，记录变量名、数量、单位和可选 ref、observation。unit 是你声明的结果单位，公式不会自动核对量纲。保留公式和输入，用 quantity 填写结果。",
        ["expression", "unit"],
        expression={"type": "string", "minLength": 1, "maxLength": 512},
        inputs={"type": "array", "items": _INPUT, "maxItems": 32},
        unit=_UNIT,
    ),
    "convert": _tool(
        "convert",
        "同量纲单位换算，如 kWh 转 GJ。保留输入、出处 ref 和读数字段名 observation，quantity 为换算结果。单位区分大小写，功率转换为能量需要时长，请另用 evaluate。",
        ["quantity", "from_unit", "to_unit"],
        quantity={"type": "number"},
        from_unit=_KNOWN,
        to_unit=_KNOWN,
        ref=_REF,
        observation=_REF,
    ),
}


def call(name: str, args: dict) -> types.CallToolResult:
    try:
        if name not in TOOLS or not Draft202012Validator(
            TOOLS[name].input_schema
        ).is_valid(args):
            raise CalculationError("请核对参数类型、支持的单位、变量名和长度范围。")
        result = _calculate(name, args)
        if len(json.dumps(result, ensure_ascii=False).encode()) > 16384:
            raise CalculationError("输入记录过长，请分步计算。")
    except UnicodeError:
        result = {"ok": False, "error": "输入文字编码无效。"}
    except ZeroDivisionError:
        result = {"ok": False, "error": "分母为零，请检查输入值。"}
    except CalculationError as exc:
        result = {"ok": False, "error": str(exc)}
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
