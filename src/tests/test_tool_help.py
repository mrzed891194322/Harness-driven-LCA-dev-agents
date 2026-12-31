"""The help index follows the current grants and reading it has no workflow effect."""

import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from backend.lca import tool_groups, tool_help
from backend.lca.control import Control, descriptors
from backend.lca.definitions import Catalog
from backend.lca.pages import fits
from backend.lca.planning import Plan, _assignment
from harness.tools.calculation.main import TOOLS
from tests.test_foreground_actions import EDITOR_CONTROLS, narrow_editor
from tests.test_foreground_items import editor
from tests.test_mapping_actions import make

ROOT = Path(__file__).resolve().parents[2]
_EDIT_GUIDES = ("edit", "batch_edit", "process", "factor_analysis", "system_result")
_NARROW = (
    "set_summary",
    "declare_no_data",
    "add_flows",
    "add_observations",
    "add_parameters",
    "add_missing",
    "add_missing_observations",
    "add_missing_parameters",
    "add_grouped_flows",
    "add_grouped_subtotal",
    "group_items",
    "adopt_calculated_flow",
    "adopt_calculated_observation",
    "adopt_calculated_parameter",
    "add_derived_flow",
    "add_derived_observation",
    "add_derived_parameter",
    "correct_item",
    "remove_item",
)


def foreground_editor(tmp_path):
    old = narrow_editor(tmp_path)
    old.spec["agents"][old.actor] = dict(
        grouped=True,
        controls=["help", *EDITOR_CONTROLS],
        tools=["calculation.evaluate", "calculation.convert"],
    )
    return make(old.project, old.spec, tmp_path, old.actor)


def assigned_role(workflow, actor):
    catalog = Catalog(ROOT)
    context = dict(
        schema=catalog.schemas[workflow], sources=[dict(id="source-a")]
    )
    spec = _assignment(
        ROOT, catalog.nodes[workflow], Plan(workflow=workflow), **context
    )
    tools = descriptors({**spec, **context, "key": workflow}, actor)
    return spec["agents"][actor], tools


def mounted(c, *controls, tools=()):
    c.spec["agents"][c.actor] = dict(
        grouped=True, controls=["help", *controls], tools=list(tools)
    )
    return Control(c.project, c.spec, c.actor, c.turn)


def test_help_is_explicit_and_filtered_by_operation_and_read_target(tmp_path):
    old = editor(tmp_path)
    assert "help" not in old.tools
    assert old.call("help", tool="schema") == old.denied()
    assert "help" not in mounted(old, "read_source").tools
    c = mounted(old, "read_receipt", tools=["calculation.convert"])
    assert set(c.call("help", tool="schema")["topics"]) == {"receipt"}
    assert set(c.call("help", tool="calculation")["topics"]) == {"convert"}
    for tool, topic in [
        ("schema", "read"),
        ("schema", "edit"),
        ("schema", "batch_edit"),
        ("calculation", "evaluate"),
        ("calculation", "variables"),
        ("schema", "../../README"),
        ("/tmp", "read"),
    ]:
        assert c.call("help", tool=tool, topic=topic) == c.denied()
    assert (
        c.call("help", tool="schema", path="README.md")["code"] == "invalid_arguments"
    )
    assert c.call("help")["code"] == "invalid_arguments"
    assert c.call("read") == c.denied()
    assert c.call("edit", fields={"coverage": "partial"}) == c.denied()


def test_help_cannot_read_or_change_a_revision_or_end_a_turn(tmp_path):
    c = mounted(editor(tmp_path), "read", "read_source", "edit", "inspect_schema")
    original = c.project.read(c.spec["key"])
    index = c.call("help", tool="schema")
    assert set(index["topics"]) == {"read", "edit", "inspect", "batch_edit"}
    assert "text" not in index
    assert c.call("help", tool="schema", topic="read")["ok"]
    assert c.revision is None
    assert not c.call("edit", fields={"coverage": "partial"})["ok"]
    assert c.call("read")["ok"]
    rev = c.revision
    for name, args, topic in (
        ("inspect_schema", dict(field="coverage", values={}), "inspect"),
        ("edit", dict(items=[], fields={}), "batch_edit"),
        ("edit", dict(changes=[], fields={}), "edit"),
    ):
        error = c.call(name, **args)
        assert not error["ok"]
        assert error["help"] == {"tool": "schema", "topic": topic}
        assert c.call("help", **error["help"])["text"]
    assert c.call("edit", process={}) == c.denied()
    assert not c.submission.exists() and not c.rejections.exists()
    assert c.revision == rev and c.project.read(c.spec["key"]) == original
    c.spec["sources"] = []
    unbound = mounted(c, "read", "read_source", "edit")
    assert "batch_edit" not in unbound.call("help", tool="schema")["topics"]


def test_validation_refers_to_help_without_hiding_the_first_problem(tmp_path):
    c = mounted(editor(tmp_path), "read", "validate")
    result = tool_groups.feedback("validate", c.call("validate"))
    assert result["ok"] and not result["valid"] and result["errors"]
    assert result["help"] == {"tool": "schema", "topic": "validate"}
    assert c.call("help", **result["help"])["ok"]
    assert c.revision is None


def test_read_only_loads_requested_registered_page(tmp_path, monkeypatch):
    root = tmp_path / "tools"
    monkeypatch.setattr(tool_help, "_TOOLS", root)
    page = root / "schema/docs/read.md"
    page.parent.mkdir(parents=True)
    c = mounted(editor(tmp_path), "read")
    assert "read" in c.call("help", tool="schema")["topics"]
    args = dict(tool="schema", topic="read")
    missing = c.call("help", **args)
    assert not missing["ok"] and str(root) not in str(missing)
    page.write_text("读取当前稿", encoding="utf8")
    assert c.call("help", **args)["text"] == "读取当前稿"
    for invalid in (b"", b"\xff", b"x" * 8193):
        page.write_bytes(invalid)
        assert c.call("help", **args) == missing
    unknown = page.with_name("private.md")
    unknown.write_text("private")
    assert c.call("help", tool="schema", topic="private") == c.denied()
    page.unlink()
    page.symlink_to(unknown)
    assert c.call("help", **args) == missing


def test_roles_only_see_pages_for_their_active_tools():
    catalog = Catalog(ROOT)
    seen = set()
    for node in catalog.public()["nodes"]:
        key = node["id"]
        context = dict(schema=catalog.schemas[key], sources=[dict(id="source-a")])
        spec = _assignment(ROOT, catalog.nodes[key], Plan(workflow=key), **context)
        for actor, role in spec["agents"].items():
            tools = descriptors({**spec, **context, "key": key}, actor)
            routes = tool_groups.registered(role, tools)
            assert routes["mcp__harness_control__help"] == "mcp__workflow__help"
            assert "workflow.help" in role["prompt"]
            index = tool_help.catalog(role, tools)
            assert ("calculation" in index) == ("calculation.evaluate" in role["tools"])
            schema_topics = index.get("schema", {})
            assert ("edit" in schema_topics) == ("edit" in tools)
            if "edit" not in tools:
                for topic in _EDIT_GUIDES:
                    assert topic not in schema_topics
            for tool, topics in index.items():
                for topic in topics:
                    page = tool_help.read(index, tool, topic)
                    assert page["ok"] and page["text"] and fits(page)
                    assert page["text"] not in role["prompt"]
                    if tool == "schema":
                        op = tool_help._SCHEMA[topic][0]
                        rule = tools[op]["inputSchema"]
                    else:
                        op = tool_help._CALCULATION[topic][0]
                        rule = TOOLS[op].input_schema
                    examples = re.findall(r"```json\n(.*?)\n```", page["text"], re.S)
                    assert examples
                    for example in examples:
                        Draft202012Validator(rule).validate(json.loads(example))
                    seen.add((tool, topic))
    assert seen == {
        (group, file.stem)
        for group in ("schema", "calculation")
        for file in (ROOT / "harness/tools" / group / "docs").glob("*.md")
    }


def test_foreground_editor_help_hides_generic_edit_and_lists_narrow_actions(tmp_path):
    c = foreground_editor(tmp_path)
    assert "edit" not in c.tools
    assert "add_flows" in c.tools
    index = c.call("help", tool="schema")
    topics = index["topics"]
    for topic in _EDIT_GUIDES:
        assert topic not in topics
    for topic in _NARROW:
        assert topic in topics
    assert "read" in topics and "inspect" in topics and "validate" in topics


def test_foreground_editor_cannot_read_generic_edit_pages(tmp_path):
    c = foreground_editor(tmp_path)
    denied = c.denied()
    for topic in _EDIT_GUIDES:
        reply = c.call("help", tool="schema", topic=topic)
        assert reply == denied
        assert "text" not in reply
        assert "schema.edit" not in str(reply)


def test_foreground_editor_reads_narrow_pages_matching_action_schemas(tmp_path):
    c = foreground_editor(tmp_path)
    for topic in _NARROW:
        page = c.call("help", tool="schema", topic=topic)
        assert page["ok"] and page["text"]
        assert "schema.edit" not in page["text"]
        assert f"schema.{topic}" in page["text"]
        examples = re.findall(r"```json\n(.*?)\n```", page["text"], re.S)
        assert examples
        rule = c.tools[topic]["inputSchema"]
        for example in examples:
            Draft202012Validator(rule).validate(json.loads(example))
    error = c.call("add_flows", rows=[])
    assert not error["ok"]
    assert error["help"] == {"tool": "schema", "topic": "add_flows"}
    assert c.call("help", **error["help"])["text"]


def test_roles_with_schema_edit_still_read_original_edit_pages():
    for workflow, actor in (
        ("foreground", "calculator"),
        ("model", "editor"),
        ("impact_analysis", "analyst"),
    ):
        role, tools = assigned_role(workflow, actor)
        assert "edit" in tools
        index = tool_help.catalog(role, tools)
        assert "edit" in index["schema"]
        page = tool_help.read(index, "schema", "edit")
        assert page["ok"] and "schema.read" in page["text"]
        if "items" in tools["edit"]["inputSchema"]["properties"]:
            assert "batch_edit" in index["schema"]
            batch = tool_help.read(index, "schema", "batch_edit")
            assert batch["ok"] and "schema.edit" in batch["text"]
        if "process" in tools["edit"]["inputSchema"]["properties"]:
            assert "process" in index["schema"]
            process = tool_help.read(index, "schema", "process")
            assert process["ok"] and "schema.edit" in process["text"]
        if "factor_analysis" in tools["edit"]["inputSchema"]["properties"]:
            assert "factor_analysis" in index["schema"]
            factor = tool_help.read(index, "schema", "factor_analysis")
            assert factor["ok"] and "schema.edit" in factor["text"]
        if "system_result" in tools["edit"]["inputSchema"]["properties"]:
            assert "system_result" in index["schema"]
            system = tool_help.read(index, "schema", "system_result")
            assert system["ok"] and "schema.edit" in system["text"]
        for topic in _NARROW:
            assert topic not in index["schema"]
            assert tool_help.read(index, "schema", topic) is None
