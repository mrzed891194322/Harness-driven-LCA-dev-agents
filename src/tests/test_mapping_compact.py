"""Intent tools and negative capability checks with arbitrary names and units."""

import pytest

from backend.lca.access import denial_catalog, permission_hint
from backend.lca.control import Control
from tests.test_mapping_actions import ALT, PRIMARY, compute, ok

pytest_plugins = ["tests.test_mapping_actions"]


@pytest.fixture
def workers(editor, tmp_path):
    spec = editor.spec
    spec["agents"] = {
        "author": dict(
            write=True,
            mapping_tools="compact",
            tools=["calculation.convert"],
            contacts=["catalog"],
        ),
        "catalog": dict(
            write=False,
            mapping_tools="candidates",
            tools=["control_openlca.inspect_provider"],
            contacts=["author", "reader"],
        ),
        "reader": dict(
            write=False, review=True, tools=["calculation.convert"], contacts=["author"]
        ),
        "other": dict(write=True, tools=["calculation.convert"], contacts=["author"]),
    }
    spec["delivery"] = dict(by="author")
    for key in spec["agents"]:
        (tmp_path / key).mkdir()
    return {k: Control(editor.project, spec, k, tmp_path / k) for k in spec["agents"]}


def record(c):
    ok(c, "read")
    return ok(
        c,
        "map_record",
        id="focus",
        flow="steam recovery",
        observations=[dict(source="sheet", cell="Utility!C4", unit="MJ")],
        reason="meter",
    )


def selection(**extra):
    return {
        **dict(
            id="focus",
            receipt=ALT,
            state="proxy",
            reason="meter at plant",
            basis_quote="power",
            boundary="clear",
            fulfillment="not_required",
        ),
        **extra,
    }


@pytest.mark.parametrize(
    "name",
    [
        "edit",
        "map_record",
        "map_select",
        "map_summary",
        "map_item",
        "deliver",
        "calculation.convert",
        "mcp__calculation__convert",
        "mcp__harness_control__edit",
    ],
)
def test_no_permission_names_only_allowed_contacts(workers, name):
    c = workers["catalog"]
    before = ok(c, "read")
    result = c.call(name, actor="author", replace=True)
    assert (
        not result["ok"]
        and result["code"] == "permission_denied"
        and "无权限" in result["error"]
    )
    assert not c.submission.exists() and ok(c, "read") == before
    check = ok(c, "check_access", operation=name)
    assert not check["allowed"] and check["contacts"] == result["contacts"]
    assert "other" not in check["contacts"]
    if name.endswith("convert"):
        assert check["contacts"] == ["author", "reader"]
        assert "send" in result["error"]
    if name == "deliver":
        assert check["contacts"] == ["author"]
        assert (
            "author" in denial_catalog(c.spec, c.actor)["mcp__harness_control__deliver"]
        )
    assert "other" not in permission_hint(c.spec, c.actor)


def test_no_indirect_suggestion_or_new_tool_grant(workers):
    c = workers["author"]
    assert ok(c, "check_access", operation="calculation.convert")["allowed"]
    assert ok(c, "check_access", operation="review")["contacts"] == []
    assert not c.call("calculation.convert", quantity=1)["ok"]
    assert "map_item" not in c.tools
    assert not c.call("send", to="reader", message="check")["ok"]


def test_propose_only_and_auto_receipt(workers):
    author = workers["author"]
    c = workers["catalog"]
    assert record(author)["quantity"] == 36
    before = ok(c, "read")["data"]["data"]["items"][0]
    offer = dict(
        id="focus", alternatives=[dict(receipt=ALT, reason="matching product")]
    )
    for patch in [
        dict(state="matched"),
        dict(replace=True),
        dict(id="other"),
        dict(actor="author"),
        dict(alternatives=[dict(receipt=PRIMARY, reason="check", selected=True)]),
    ]:
        assert not c.call("map_candidates", **{**offer, **patch})["ok"]
    assert ok(c, "map_candidates", **offer)["candidate_count"] == 1
    after = ok(c, "read")["data"]["data"]["items"][0]
    assert {k for k in after if before.get(k) != after[k]} == {"candidates", "trace"}
    assert after["trace"][-1]["actor"] == "catalog"
    assert not author.call("map_select", **selection())["ok"]  # stale writer
    ok(author, "read")
    chosen = ok(author, "map_select", **selection())
    rid = chosen["auto_conversion"]
    rec = ok(c, "read", calculation_id=rid)["calculation"]
    assert rec["quantity"] == 10 and rec["unit"] == "kWh"
    assert not c.call("read", calculation_id="calc_" + "0" * 24)["ok"]
    ok(author, "map_summary", database_status="available")
    receipt = ok(author, "deliver")["receipt"]
    assert receipt["calculations"][rid] == rec
    assert receipt["accounting"][0]["quantity"] == 10


def test_no_conversion_permission_and_no_numerical_guess(workers):
    c = workers["author"]
    c.spec["agents"]["author"]["tools"] = []
    record(c)
    before = ok(c, "read")
    r = c.call("map_select", **selection())
    assert r["code"] == "permission_denied" and not r["ok"] and ok(c, "read") == before
    assert ok(c, "map_select", **selection(hold=True))["status"] == "held"
    assert ok(c, "map_summary", database_status="available")["coverage"] == "partial"
    assert ok(c, "deliver")["receipt"]["accounting"] == []


def test_incompatible_units_defer_without_erasing_observation(workers):
    c = workers["author"]
    record(c)
    assert not c.call(
        "map_select", **selection(receipt=PRIMARY, basis_quote="net output")
    )["ok"]
    ok(c, "map_defer", id="focus", reason="missing product definition")
    ok(c, "map_summary")
    assert ok(c, "read")["data"]["gaps"] == ["focus — missing product definition"]
    assert ok(c, "deliver")["receipt"]["accounting"] == []


def test_explicit_measurement_basis_converts_same_unit(workers):
    c = workers["author"]
    ok(c, "read")
    ok(
        c,
        "map_record",
        id="input",
        flow="slurry",
        observations=[dict(source="src", line=2, value=13, unit="kg")],
        reason="weighed",
    )
    conv = compute(
        expression="gross/4",
        inputs=[dict(name="gross", quantity=13, unit="kg", ref="src#L2")],
        unit="kg",
    )
    r = ok(
        c,
        "map_select",
        **selection(
            id="input", receipt=PRIMARY, basis_quote="net output", conversion_id=conv
        ),
    )
    assert "auto_conversion" not in r
    ok(c, "map_summary", database_status="available")
    assert ok(c, "deliver")["receipt"]["accounting"][0]["quantity"] == 3.25


def test_bound_record_does_not_accept_raw_values(workers):
    a = workers["author"]
    a.spec["inputs"]["inventory"] = {
        "data": {
            "items": [
                dict(id="source", quantity=11, unit="kg", flow="sample", state="known")
            ]
        }
    }
    c = Control(a.project, a.spec, a.actor, a.turn)
    ok(c, "read")
    assert not c.call(
        "map_record", id="f", inventory_id="source", flow="forged", reason="read"
    )["ok"]
    assert (
        ok(c, "map_record", id="f", inventory_id="source", reason="controlled")[
            "quantity"
        ]
        == 11
    )


def test_shorthand_is_readable_and_never_grants_write(workers):
    r = workers["reader"]
    p = ok(r, "inspect_schema", path="data.items[]", values={"state": "proxy"})[
        "schema"
    ]
    assert not p["writable"] and p["path"] == "/data/items/-"
    assert not r.call("edit", path="context", fields={"database_status": "available"})[
        "ok"
    ]
    c = workers["author"]
    record(c)
    assert (
        ok(c, "inspect_schema", path="$.data.items[0]")["schema"]["path"]
        == "/data/items/0"
    )
    assert not c.call("edit", path="data..items[0]", fields={"reason": "bad"})["ok"]
    ok(c, "edit", path="data.items[0]", fields={"reason": "checked"})
    assert ok(c, "read")["data"]["data"]["items"][0]["reason"] == "checked"
