"""Synthetic LCA arithmetic, receipt isolation and an MCP stdio round trip."""

import asyncio
import json
import re
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from backend.lca.pi import business_bindings
from harness.tools._adapter import load_plugin
from harness.tools.calculation.main import call


@pytest.fixture(autouse=True)
def isolated_calculation_environment(monkeypatch):
    monkeypatch.delenv("LCA_CALC_DIR", raising=False)


def invoke(name="evaluate", *, fails=False, **kwargs):
    response = call(name, kwargs)
    data = json.loads(response.content[0].text)
    assert response.is_error == fails
    assert data["ok"] != fails
    if fails:
        assert data["error"] and "quantity" not in data
    else:
        assert re.fullmatch(r"calc_[0-9a-f]{24}", data["calculation_id"])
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
    invoke(fails=True, expression="x", inputs=[variable], values={"x": 1}, unit="kg")
    invoke(fails=True, expression="x", values={"x": False}, unit="kg")
    invoke(fails=True, expression="x", values={"x" * 97: 1}, unit="kg")
    invoke(
        fails=True, expression="1", values={f"v{i}": i for i in range(33)}, unit="kg"
    )
    invoke(
        fails=True,
        expression="x",
        inputs=[{**variable, "item_id": "a", "observation": "b"}],
        unit="kg",
    )
    invoke(fails=True, expression="1", unit="kg", places=99)
    invoke(fails=True, expression="1", unit="kg", places=True)
    invoke(fails=True, expression="1", unit="kg", other="ignored")
    invoke(fails=True, expression="1", unit=" ")
    invoke("unknown", fails=True)


def test_short_form_and_unused_inputs():
    name = "converted_mass_before_normalization"
    short = invoke(expression=f"{name} / b", values={name: 12, "b": 3}, unit="kg")
    assert short["exact"] == "4"
    assert short["inputs"] == [
        {"name": name, "quantity": 12, "unit": "1"},
        {"name": "b", "quantity": 3, "unit": "1"},
    ]
    literal = invoke(expression="12 / 3", inputs=short["inputs"], unit="kg")
    assert literal["inputs"] == [] and literal["exact"] == "4" and literal["warning"]
    bad = invoke(expression="b", fails=True, inputs=short["inputs"], unit="kg")
    assert name in bad["error"]


def test_reuse_uses_exact_not_displayed_or_binary_value(tmp_path, monkeypatch):
    monkeypatch.setenv("LCA_CALC_DIR", str(tmp_path))
    first = invoke(expression="1/3", unit="g", places=2)
    assert first["exact"] == "1/3" and first["quantity"] == 0.33
    assert first["decimal"] == "0." + "3" * 34
    ref = {
        "name": "part",
        "calculation_id": first["calculation_id"],
        "item_id": "i-part",
    }
    count = {"name": "n", "quantity": 3, "unit": "1"}
    second = invoke(expression="part * n", inputs=[ref, count], unit="g")
    assert second["exact"] == "1" and second["quantity"] == 1
    assert second["inputs"] == [{**ref, "quantity": 1 / 3, "unit": "g"}, count]
    replay = invoke(expression=second["formula"], inputs=second["inputs"], unit="g")
    assert replay["exact"] == "1"
    for result in [first, second, replay]:
        assert (
            json.loads((tmp_path / (result["calculation_id"] + ".json")).read_bytes())
            == result
        )
    for change in ({"quantity": 0.33}, {"unit": "kg"}):
        invoke(fails=True, expression="part", inputs=[{**ref, **change}], unit="g")
    assert len(list(tmp_path.iterdir())) == 3


def test_only_current_run_valid_receipts_and_no_replace(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setenv("LCA_CALC_DIR", str(run))
    with monkeypatch.context() as patch:
        patch.setattr(
            "harness.tools.calculation.main.secrets.token_hex", lambda n: "f" * (2 * n)
        )
        first = invoke(expression="2", unit="g")
        key = first["calculation_id"]
        original = run / f"{key}.json"
        invoke(fails=True, expression="9", unit="kg")
        assert (
            list(run.iterdir()) == [original]
            and json.loads(original.read_bytes()) == first
        )

    def reject(calc_id):
        invoke(
            fails=True,
            expression="x",
            inputs=[{"name": "x", "calculation_id": calc_id}],
            unit="g",
        )

    monkeypatch.delenv("LCA_CALC_DIR", raising=False)
    reject(key)
    monkeypatch.setenv("LCA_CALC_DIR", str(tmp_path))
    reject(key)
    reject("run/" + key)
    monkeypatch.setenv("LCA_CALC_DIR", str(run))
    reject("../" + key)
    reject("calc_" + "0" * 24)
    for changes in (
        {"calculation_id": "calc_" + "0" * 24},
        {"exact": "3"},
        {"quantity": 999},
    ):
        original.write_text(json.dumps({**first, **changes}))
        reject(key)


def test_reject_link_outside_run(tmp_path, monkeypatch):
    monkeypatch.setenv("LCA_CALC_DIR", str(tmp_path))
    first = invoke(expression="1", unit="g")
    key = first["calculation_id"]
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setenv("LCA_CALC_DIR", str(run))
    try:
        (run / f"{key}.json").symlink_to(tmp_path / f"{key}.json")
    except OSError:
        pytest.skip("Symlinks not available on this filesystem")
    invoke(
        fails=True,
        expression="x",
        inputs=[{"name": "x", "calculation_id": key}],
        unit="g",
    )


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


def test_stdio_calculation_round_trip(tmp_path):
    root = Path(__file__).resolve().parents[2]
    server = load_plugin(root, "calculation").mcp_servers[0]
    permitted = set(server.permissions.readonly_tools)
    assert permitted == {"evaluate", "convert"}
    bindings = business_bindings(root, [f"calculation.{name}" for name in permitted])
    binding = bindings["calculation"]
    assert binding["command"] == sys.executable
    params = StdioServerParameters(
        command=binding["command"],
        args=binding["args"],
        env={"LCA_CALC_DIR": str(tmp_path)},
    )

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
                    "item_id": "i-meter",
                },
            )
            assert not energy.is_error
            converted = json.loads(energy.content[0].text)
            assert converted["quantity"] == 0.22 and converted["exact"] == "279/1250"
            assert converted["inputs"][0]["item_id"] == "i-meter"
            key = converted["calculation_id"]
            assert json.loads((tmp_path / f"{key}.json").read_bytes()) == converted
            scaled = await client.call_tool(
                "evaluate",
                {
                    "expression": "a * 10000",
                    "unit": "GJ",
                    "inputs": [{"name": "a", "calculation_id": key}],
                },
            )
            assert json.loads(scaled.content[0].text)["exact"] == "2232"
            assert len(list(tmp_path.iterdir())) == 3

    asyncio.run(run())
