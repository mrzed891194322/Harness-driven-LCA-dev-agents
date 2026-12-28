"""Synthetic LCA arithmetic and a round trip through the read-only MCP server."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from backend.lca.pi import business_bindings
from harness.tools._adapter import load_plugin
from harness.tools.calculation.main import call


def invoke(name="evaluate", *, fails=False, **kwargs):
    response = call(name, kwargs)
    data = json.loads(response.content[0].text)
    assert response.is_error == fails
    assert data["ok"] != fails
    if fails:
        assert data["error"] and "quantity" not in data
    return data


def test_basis_sum_difference_and_rounding():
    inputs = [
        {
            "name": "feed",
            "quantity": 10.4,
            "unit": "kg",
            "ref": "s-input#p.3",
            "observation": "measured_feed",
        },
        {"name": "loss", "quantity": 0.4, "unit": "kg"},
        {"name": "extra", "quantity": 2, "unit": "kg"},
        {"name": "target", "quantity": 1, "unit": "L"},
        {"name": "base", "quantity": 7, "unit": "L"},
    ]
    formula = "(feed - loss + extra) * target / base"
    result = invoke(expression=formula, inputs=inputs, places=3, unit="kg")
    assert result["quantity"] == 1.714
    assert result["decimal"].startswith("1.71428571428")
    assert result["inputs"] == inputs and result["formula"] == formula
    assert result["places"] == 3 and result["unit"] == "kg"
    assert invoke(expression="0.1+0.2-0.3", unit="kg")["quantity"] == 0
    assert invoke(expression="(1/3)*3-1", unit="kg")["quantity"] == 0
    assert invoke(expression="-(2.125)", unit="kg", places=2)["quantity"] == -2.12
    assert invoke(expression="2.135", unit="kg", places=2)["quantity"] == 2.14
    assert invoke(expression="1e-3 * 3.5", unit="kg")["quantity"] == 0.0035


@pytest.mark.parametrize(
    "value,source,target,expected",
    [
        (8, "kWh", "GJ", 0.0288),
        (0.5, "kg", "mg", 500000),
        (25, "L", "m³", 0.025),
        (1, "d", "min", 1440),
        (0.5, "MW", "kW", 500),
        (8, "mol", "kmol", 0.008),
        (450, "mm", "m", 0.45),
        (75, "%", "1", 0.75),
    ],
)
def test_conversions_replay_as_formulas(value, source, target, expected):
    result = invoke(
        "convert",
        quantity=value,
        from_unit=source,
        to_unit=target,
        ref="s-input#row1",
        observation="meter",
    )
    assert result["quantity"] == expected and result["unit"] == target
    assert result["inputs"][0]["ref"] == "s-input#row1"
    assert result["inputs"][0]["observation"] == "meter"
    replay = invoke(expression=result["formula"], inputs=result["inputs"], unit=target)
    assert replay["quantity"] == expected


def test_rejects_invalid_units_numbers_and_variables():
    for source, target in (("kg", "m3"), ("kW", "kWh"), ("MJ", "foo"), ("kg", "kmol")):
        invoke("convert", fails=True, quantity=5, from_unit=source, to_unit=target)
    for value in (True, "5", float("inf"), float("nan"), 1e108):
        invoke("convert", fails=True, quantity=value, from_unit="kg", to_unit="g")
    variable = {"name": "x", "quantity": 4, "unit": "kg"}
    for items in (
        [variable, variable],
        [{**variable, "quantity": False}],
        [variable] * 33,
    ):
        invoke(fails=True, expression="x", inputs=items, unit="kg")
    invoke(fails=True, expression="1", inputs=[variable], unit="kg")
    invoke(fails=True, expression="1", unit="kg", places=99)
    invoke(fails=True, expression="1", unit="kg", places=True)
    invoke(fails=True, expression="1", unit="kg", other="ignored")
    invoke(fails=True, expression="1", unit=" ")
    invoke("unknown", fails=True)


def test_rejects_code_unbound_inputs_and_unbounded_operations():
    for expr in [
        "unknown+1",
        "1/(2-2)",
        "abs(-2)",
        "True",
        "2**100000",
        "1//2",
        "2.real",
        "x.__class__",
        "1+(",
        "0x1",
        "2 if 1 else 3",
        "1e9999999",
        "1e-99*1e-99",
        "+".join(["1"] * 110),
        "*".join(["1e100"] * 14),
        "1" * 513,
    ]:
        invoke(fails=True, expression=expr, unit="kg")


def test_stdio_calculation_round_trip():
    root = Path(__file__).resolve().parents[2]
    server = load_plugin(root, "calculation").mcp_servers[0]
    permitted = set(server.permissions.readonly_tools)
    assert permitted == {"evaluate", "convert"}
    bindings = business_bindings(root, [f"calculation.{name}" for name in permitted])
    binding = bindings["calculation"]
    assert binding["command"] == sys.executable
    params = StdioServerParameters(command=binding["command"], args=binding["args"])

    async def run():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == permitted
            assert all(t.annotations.read_only_hint for t in tools)
            failed = await client.call_tool(
                "evaluate", {"expression": "1/0", "unit": "kg"}
            )
            assert failed.is_error and "分母" in failed.content[0].text
            result = await client.call_tool(
                "evaluate",
                {
                    "expression": "power * hours",
                    "inputs": [
                        {"name": "power", "quantity": 15.5, "unit": "kW"},
                        {"name": "hours", "quantity": 4, "unit": "h"},
                    ],
                    "unit": "kWh",
                },
            )
            assert not result.is_error
            output = json.loads(result.content[0].text)
            assert output["quantity"] == 62
            energy = await client.call_tool(
                "convert",
                {
                    "quantity": output["quantity"],
                    "from_unit": output["unit"],
                    "to_unit": "GJ",
                    "places": 2,
                },
            )
            assert not energy.is_error
            assert json.loads(energy.content[0].text)["quantity"] == 0.22

    asyncio.run(run())
