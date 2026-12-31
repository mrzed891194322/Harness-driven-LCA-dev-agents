"""Synthetic LCA arithmetic, receipt isolation and an MCP stdio round trip."""

import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import CallToolResult, TextContent

from backend.lca import calculations
from backend.lca.control import Control
from backend.lca.pi import business_bindings, launch_spec
from backend.lca.storage import Project, atomic_json
from harness.tools._adapter import load_plugin
from harness.tools.calculation.main import call


@pytest.fixture(autouse=True)
def isolated_calculation_environment(monkeypatch):
    monkeypatch.delenv("LCA_CALC_DIR", raising=False)
    monkeypatch.delenv("LCA_CALC_DRAFT", raising=False)


def _data(response: CallToolResult) -> dict:
    first = response.content[0]
    assert isinstance(first, TextContent)
    return json.loads(first.text)


def invoke(name="evaluate", *, fails=False, **kwargs):
    response = call(name, kwargs)
    data = _data(response)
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
    assert result["quantity"] == 12 / 7 and result["rounded_quantity"] == 1.714
    assert result["decimal"].startswith("1.71428571428")
    assert result["inputs"] == inputs and result["formula"] == formula
    assert result["places"] == 3 and result["unit"] == "kg"
    assert invoke(expression="0.1+0.2-0.3", unit="kg")["quantity"] == 0
    assert invoke(expression="(1/3)*3-1", unit="kg")["quantity"] == 0
    assert (
        invoke(expression="-(2.125)", unit="kg", places=2)["rounded_quantity"] == -2.12
    )
    assert invoke(expression="2.135", unit="kg", places=2)["rounded_quantity"] == 2.14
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
    assert first["exact"] == "1/3" and first["quantity"] == 1 / 3
    assert first["rounded_quantity"] == 0.33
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
    assert "command" in binding and "args" in binding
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
            assert all(t.annotations and t.annotations.read_only_hint for t in tools)
            failed = await client.call_tool(
                "evaluate", {"expression": "1/0", "unit": "kg"}
            )
            assert failed.is_error and "分母" in _data(failed)["error"]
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
            output = _data(result)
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
            converted = _data(energy)
            assert converted["rounded_quantity"] == 0.22
            assert converted["quantity"] == 0.2232 and converted["exact"] == "279/1250"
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
            assert _data(scaled)["exact"] == "2232"
            assert len(list(tmp_path.iterdir())) == 3

    asyncio.run(run())


@pytest.fixture
def foreground(tmp_path, monkeypatch):
    """Exercise the launcher's binding with a disposable project."""
    root = Path(__file__).resolve().parents[2]
    plugin = Path("harness/tools/calculation")
    shutil.copytree(root / plugin, tmp_path / plugin)
    project = Project(tmp_path, "case", workspace=True)
    spec = dict(
        run_id="run",
        output="foreground",
        schema=json.loads((root / "harness/schemas/foreground.json").read_bytes()),
        key="foreground",
        owner="run--0",
        workspace=True,
        node_id="task",
        sources=[],
        delivery={"by": "A"},
        agents={
            "A": dict(
                prompt="核算",
                model="provider/model",
                tools=["calculation.evaluate", "calculation.convert"],
            )
        },
    )
    atomic_json(
        project._file(".run.json"), dict(run_id="run", output="foreground", revision=0)
    )
    project.start(
        "foreground", "run--0", {"type": "foreground@5", "data": {"items": []}}
    )
    launch = launch_spec(
        tmp_path,
        Control(project, spec, "A", tmp_path),
        tmp_path / "agent",
        tmp_path / "session",
        1,
    )
    assert launch.permission_policy.allowed_read_globs == []
    binding = launch.mcp_bindings["calculation"]
    assert "env" in binding
    env = binding["env"]
    for key in ("LCA_CALC_DIR", "LCA_CALC_DRAFT"):
        monkeypatch.setenv(key, env[key])
    # Test workspaces contain only the tool. Use the installed backend source.
    env["PYTHONPATH"] = env["PYTHONPATH"].replace(str(tmp_path), str(root))
    return project, Path(env["LCA_CALC_DIR"]), binding


def _edit_rows(project, *rows):
    return project.edit(
        "foreground",
        "run--0",
        project.read("foreground")["revision"],
        [dict(op="replace", path="/data/items", value=list(rows))],
    )


def _derived(row_id, result):
    return dict(
        id=row_id,
        state="known",
        quantity=result["quantity"],
        unit=result["unit"],
        trace=[{k: result[k] for k in ("formula", "inputs", "calculation_id")}],
    )


def test_live_row_exact_chain_and_conversion(foreground):
    project, folder, binding = foreground
    third = invoke(expression="1/3", unit="kg", places=2)
    source = _derived("source", third)
    _edit_rows(project, source)
    params = StdioServerParameters(
        command=binding["command"], args=binding["args"], env=binding["env"]
    )

    async def run():
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            args = dict(
                expression="s*3", inputs=[dict(name="s", item_id="source")], unit="kg"
            )
            output = await client.call_tool("evaluate", args)
            assert not output.is_error, output.content
            value = _data(output)
            assert source["quantity"] == 1 / 3 and value["exact"] == "1"
            assert value["inputs"] == [
                dict(
                    name="s",
                    item_id="source",
                    calculation_id=third["calculation_id"],
                    quantity=1 / 3,
                    unit="kg",
                )
            ]
            assert value["source_revision"] == project.read("foreground")["revision"]
            converted = await client.call_tool(
                "convert", dict(item_id="source", to_unit="g")
            )
            assert _data(converted)["exact"] == "1000/3"
            result = _derived("result", value)
            _edit_rows(project, source, result)
            doc = project.read("foreground")["data"]
            assert not calculations.collect(folder, doc, {})
            # A different adopted receipt can give the same displayed value.
            changed = _derived("source", invoke(expression="33/100", unit="kg"))
            _edit_rows(project, changed, result)
            assert calculations.collect(folder, project.read("foreground")["data"], {})
            refreshed = await client.call_tool("evaluate", args)
            updated = _data(refreshed)
            assert updated["exact"] == "99/100"
            assert updated["source_revision"] > value["source_revision"]

    asyncio.run(run())


def test_unadopted_intermediate_keeps_raw_row_dependency(foreground):
    project, folder, _ = foreground
    row = dict(
        id="meter", role="observation", state="known", quantity=7, unit="kg/h", trace=[]
    )
    _edit_rows(project, row)
    part = invoke(
        expression="x/3", unit="kg/h", inputs=[dict(name="x", item_id="meter")]
    )
    assert part["inputs"] == [dict(name="x", item_id="meter", quantity=7, unit="kg/h")]
    total = invoke(
        expression="p*3",
        unit="kg",
        inputs=[dict(name="p", calculation_id=part["calculation_id"])],
    )
    assert total["exact"] == "7"
    _edit_rows(project, row, _derived("total", total))
    doc = project.read("foreground")["data"]
    records = {}
    assert not calculations.collect(folder, doc, records)
    assert set(records) == {part["calculation_id"], total["calculation_id"]}
    for change in (
        dict(quantity=12),
        dict(unit="g/h"),
        dict(state="unknown"),
        dict(id="other"),
    ):
        doc["data"]["items"][0] = {**row, **change}
        assert calculations.collect(folder, doc, {})[0]["code"] == "calculation"


def test_no_blind_receipt_links_and_archived_documents(foreground):
    project, folder, _ = foreground
    first = invoke(expression="1/3", unit="kg", places=2)
    raw = dict(name="x", calculation_id=first["calculation_id"])
    args: dict = dict(expression="x*3", unit="kg")
    # An unadopted intermediate used alone was valid when calculated.
    second = invoke(inputs=[raw], **args)
    source = _derived("part", first)
    _edit_rows(project, source, _derived("result", second))
    doc = project.read("foreground")["data"]
    assert "item_id" in calculations.collect(folder, doc, {})[0]["message"]
    assert not calculations.collect(folder, dict(doc, type="foreground@4"), {})
    for bad in [
        raw,
        dict(raw, item_id="missing"),
        dict(raw, item_id="result"),
        dict(raw, item_id="part", quantity=0.33),
    ]:
        invoke(inputs=[bad], fails=True, **args)
    assert len(list(folder.iterdir())) == 2


def test_missing_ambiguous_and_foreign_rows_fail_closed(foreground, monkeypatch):
    project, folder, _ = foreground
    row = dict(id="a", state="known", quantity=1, unit="kg", trace=[])
    args: dict = dict(expression="x*3", unit="kg", inputs=[dict(name="x", item_id="a")])
    for rows in ([], [row, row], [dict(row, state="unknown")], [dict(row, unit=None)]):
        _edit_rows(project, *rows)
        invoke(fails=True, **args)
    _edit_rows(project, row)
    binding = json.loads(os.environ["LCA_CALC_DRAFT"])
    for bad in (dict(project="other"), dict(owner="run--1"), dict(run="other")):
        monkeypatch.setenv("LCA_CALC_DRAFT", json.dumps({**binding, **bad}))
        invoke(fails=True, **args)
    assert not list(folder.iterdir())


def test_refresh_only_affected_chain(foreground):
    project, folder, _ = foreground

    def derive(target, source, factor):
        result = invoke(
            expression=f"x*{factor}", unit="kg", inputs=[dict(name="x", item_id=source)]
        )
        return _derived(target, result)

    source = _derived("source", invoke(expression="12/2", unit="kg"))
    separate = _derived("separate", invoke(expression="9+2", unit="kg"))
    _edit_rows(project, source, separate)
    mid = derive("mid", "source", 3)
    _edit_rows(project, source, separate, mid)
    final = derive("final", "mid", 2)
    extra = derive("extra", "source", 4)
    _edit_rows(project, source, separate, mid, final, extra)
    original = project.read("foreground")["data"]
    assert not calculations.collect(folder, original, {})

    def check(*rows):
        _edit_rows(project, *rows)
        return calculations.collect(folder, project.read("foreground")["data"], {})

    changed = _derived("source", invoke(expression="16/2", unit="kg"))
    errors = check(changed, separate, mid, final, extra)
    assert {e["path"].split("/")[3] for e in errors} == {"2", "4"}
    new_mid = derive("mid", "source", 3)
    new_extra = derive("extra", "source", 4)
    errors = check(changed, separate, new_mid, final, new_extra)
    assert {e["path"].split("/")[3] for e in errors} == {"3"}
    new_final = derive("final", "mid", 2)
    assert not check(changed, separate, new_mid, new_final, new_extra)
    current = project.read("foreground")["data"]["data"]["items"]
    assert [item["quantity"] for item in current] == [8, 11, 24, 48, 32]
    assert [item["quantity"] for item in original["data"]["items"]] == [
        6,
        11,
        18,
        36,
        24,
    ]
    assert current[1] == original["data"]["items"][1]
    assert not calculations.collect(folder, original, {})


def test_convert_unrounded_intermediate_and_archive_upstream(foreground):
    project, folder, _ = foreground
    intermediate = invoke(expression="1/3", unit="kg", places=2)
    key = intermediate["calculation_id"]
    result = invoke("convert", calculation_id=key, to_unit="g")
    assert result["exact"] == "1000/3"
    assert result["inputs"][0]["calculation_id"] == key
    _edit_rows(project, _derived("weight", result))
    records = {}
    assert not calculations.collect(folder, project.read("foreground")["data"], records)
    assert set(records) == {key, result["calculation_id"]}
    invoke("convert", calculation_id=key, to_unit="g", quantity=0.33, fails=True)
    invoke("convert", calculation_id=result["calculation_id"], to_unit="kg", fails=True)


def test_historical_display_and_modern_exact_values(tmp_path, monkeypatch):
    monkeypatch.setenv("LCA_CALC_DIR", str(tmp_path))
    v = invoke(expression="1/7", unit="kg", places=0)
    assert v["rounded_quantity"] == 0 and v["quantity"] == 1 / 7
    path = tmp_path / (v["calculation_id"] + ".json")
    args = dict(
        expression="a*7",
        unit="kg",
        inputs=[dict(name="a", calculation_id=v["calculation_id"])],
    )
    path.write_text(json.dumps({**v, "quantity": 0}))
    invoke(fails=True, **args)
    path.write_text(json.dumps({**v, "rounded_quantity": 1}))
    invoke(fails=True, **args)
    v["quantity"] = v.pop("rounded_quantity")
    path.write_text(json.dumps(v))
    assert invoke(**args)["exact"] == "1"
    assert json.loads(path.read_bytes()) == v
    path.write_text(json.dumps({**v, "quantity": 0.01}))
    invoke(fails=True, **args)


def test_minimal_receipt_requires_full_projection(tmp_path, monkeypatch):
    monkeypatch.setenv("LCA_CALC_DIR", str(tmp_path))
    receipt = invoke(expression="1/7", unit="kg")
    key = receipt["calculation_id"]
    path = tmp_path / (key + ".json")
    minimal = {k: v for k, v in receipt.items() if k not in ("decimal", "places")}
    args = dict(
        expression="a*7", unit="kg", inputs=[dict(name="a", calculation_id=key)]
    )
    path.write_text(json.dumps(minimal))
    assert invoke(**args)["exact"] == "1"
    for bad in (
        {"quantity": 0.143},
        {"places": 2},
        {"decimal": "0.143"},
        {"rounded_quantity": 0},
    ):
        path.write_text(json.dumps({**minimal, **bad}))
        invoke(fails=True, **args)


def test_non_foreground_evaluate_rejects_item_id_and_incomplete_input_with_direct_value_example():
    incomplete = invoke(
        fails=True,
        expression="activity",
        unit="kWh",
        inputs=[
            dict(name="activity", ref="S1#L2", observation="EL 外购电 30 kWh"),
        ],
    )
    assert "calculation_id 参数不符合" not in incomplete["error"]
    assert "quantity" in incomplete["error"] and "unit" in incomplete["error"]
    assert '"name": "activity"' in incomplete["error"] or "{name, quantity, unit" in incomplete["error"]
    row = invoke(
        fails=True,
        expression="activity",
        unit="kWh",
        inputs=[dict(name="activity", item_id="EL外购电")],
    )
    assert "item_id" in row["error"]
    assert "quantity" in row["error"] and "unit" in row["error"]


def test_targeted_manual_references_leave_simple_diagnostics_short():
    for args in (
        dict(expression="a"),
        dict(
            expression="a",
            values={"a": 1},
            inputs=[dict(name="a", quantity=1, unit="kg")],
        ),
        dict(expression="a", values={"a": 1, "b": 2}),
    ):
        assert invoke(fails=True, unit="kg", **args)["help"] == {
            "tool": "calculation",
            "topic": "variables",
        }
    mismatch = invoke("convert", fails=True, quantity=1, from_unit="kg", to_unit="L")
    assert mismatch["help"] == {"tool": "calculation", "topic": "convert"}
    assert "help" not in invoke(fails=True, expression="1/0", unit="1")
    assert "help" not in invoke(expression="2/4", unit="1")
