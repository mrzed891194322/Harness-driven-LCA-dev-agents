"""Offline node loading and real tool dispatch, without fixed agent IDs or roles."""

import json
from pathlib import Path

import pytest
import yaml

from backend.lca import annotations
from backend.lca.control import Control, descriptors
from backend.lca.definitions import Catalog
from backend.lca.planning import Plan, _assignment, resolve
from backend.lca.runtime import _prompt, run_node
from backend.lca.storage import Project

ROOT = Path(__file__).resolve().parents[2]


def define(root, agents):
    harness = root / "harness"
    folder = harness / "nodes/balance"
    (folder / "agents").mkdir(parents=True, exist_ok=True)
    (harness / "schemas").mkdir(exist_ok=True)
    (harness / "schemas/meter.json").write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {"quantity": {"type": "number"}},
                "required": ["quantity"],
            }
        )
    )
    (harness / "public").mkdir(exist_ok=True)
    (harness / "public/common.md").write_text(
        (ROOT / "harness/public/common.md").read_text("utf8")
    )
    (folder / "common.md").write_text("节点共用说明")
    for name, role in agents.items():
        (folder / f"agents/{name}.yaml").write_text(
            yaml.safe_dump({"task": f"task-{name}", "model": "test/local", **role})
        )
    (folder / "node.yaml").write_text(
        yaml.safe_dump(
            dict(
                id="balance",
                title="balance",
                description="single node",
                output="meter",
                entry=next(iter(agents)),
                agents=list(agents),
                fields=[dict(id="scope", label="Scope", required=True)],
            )
        )
    )
    return folder


@pytest.mark.parametrize("peers", [[], ["north", "east"]])
def test_node_chooses_its_own_route_and_submitter(tmp_path, peers):
    names = ["river", *peers]
    agents = {}
    for name in names:
        ops: list = [{"read": ["draft"]}, "send"]
        if name == "river":
            ops.append("edit")
        if name == "north":
            ops.append("review")
        if name == names[-1]:
            ops.append("deliver")
        agents[name] = dict(
            tools={"harness_control": ops},
            contacts=[other for other in names if other != name],
        )
    define(tmp_path, agents)
    project = Project(tmp_path, "case")
    plan = Plan(
        workflow="balance",
        fields={"scope": "chosen"},
        notes="study",
        prompts={"balance.river": "本轮限定"},
        models={"balance.river": "x/y"},
    )
    task = resolve(tmp_path, project, plan)
    (node,) = task["nodes"]
    roles = node["agents"]
    assert not (tmp_path / "harness/workflows").exists()
    assert node["delivery"] == {"by": names[-1]}
    assert roles["river"]["model"] == "x/y"
    for name, role in roles.items():
        prompt = role["prompt"]
        assert "生命周期评价" in prompt and "single node" in prompt
        assert "单人或没有联系人时无需交接" not in prompt and "send(to,message)" not in prompt
        assert "节点共用说明" in prompt and f"task-{name}" in prompt
        assert ("本轮限定" in prompt) == (name == "river")
        assert not {"write", "mapping_tools", "review", "shared_notes"} & set(role)
        assert role["read_targets"] == ["draft"]
        assert ("send" in role["actions"]) == bool(peers)
        assert ("review" in role["actions"]) == (name == "north")
        assert ("check_next" in prompt) == bool(peers)
        assert ("deliver" in role["actions"]) == (name == names[-1])
    spec = dict(
        node,
        key="meter",
        owner="trial",
        run_id="test",
        project_id="case",
        schema=task["schemas"]["meter"],
        metadata={},
        node_id=node["id"],
        checkpoint=False,
    )
    project.start("meter", "trial", {"quantity": 0})
    visited = []

    def driver(name, prompt, call):
        visited.append(name)
        assert call("read")["ok"]
        if name == "river":
            assert call("review") == Control.denied()
            assert call("edit", path="", fields={"quantity": 12})["ok"]
            if peers:
                assert call("deliver") == Control.denied()
                assert call("send", to=peers[-1], message="核对后提交")["ok"]
                return
        else:
            assert call("edit") == Control.denied()
        assert call("deliver")["accepted"]

    result = run_node(tmp_path, spec, lambda e: None, lambda: False, driver=driver)
    assert result["status"] == "accepted"
    assert visited == ["river", *peers[-1:]]  # Optional peers may be skipped.
    assert project.version("meter", "v1") == {"quantity": 12}


@pytest.mark.parametrize(
    "tools,problem",
    [
        (["read", "edit"], "唯一交卷人"),
        (["edit", "deliver"], "需要挂载 read"),
        (["read", "deliver", "edit", "bash"], "未知或重复"),
        (["read", "deliver", "edit", "help"], "tools.workflow"),
        (["read", "deliver", "edit", "map_select"], "mapping@4"),
        (["read", "deliver", "edit", "harness_control.edit"], "不能通过业务工具"),
        (
            {"harness_control": [{"read": ["draft", "other"]}, "edit", "deliver"]},
            "读取目标",
        ),
        (
            {"harness_control": [{"read": ["draft", "draft"]}, "edit", "deliver"]},
            "重复",
        ),
    ],
)
def test_invalid_grants_fail_before_launch(tmp_path, tools, problem):
    define(tmp_path, {"only": dict(tools=tools)})
    with pytest.raises(ValueError, match=problem):
        Catalog(tmp_path)


def test_prompt_and_tool_changes_have_different_effects(tmp_path):
    folder = define(tmp_path, {"unit": dict(tools=["read", "edit", "deliver"])})
    project = Project(tmp_path, "case")
    plan = Plan(workflow="balance", fields={"scope": "test"}, notes="study")
    before = resolve(tmp_path, project, plan)
    (folder / "common.md").write_text("Please call review and read sources.")
    after = resolve(tmp_path, project, plan)
    assert before["token"] != after["token"]
    assert "review" not in after["nodes"][0]["agents"]["unit"]["actions"]
    agent = folder / "agents/unit.yaml"
    agent.unlink()
    agent.symlink_to(folder / "node.yaml")
    with pytest.raises(ValueError, match="符号链接"):
        Catalog(tmp_path)


def test_reader_mounts_are_enforced_in_prompts_and_host(tmp_path):
    catalog = Catalog(ROOT)
    node = catalog.nodes["mapping"]
    spec = _assignment(
        ROOT, node, Plan(workflow="mapping"), schema=catalog.schemas["mapping"]
    )
    spec.update(
        key="mapping",
        owner="trial",
        sources=[{"id": "sample", "name": "private-name", "note": "private-note"}],
        schema=catalog.schemas["mapping"],
    )
    project = Project(tmp_path, "case")
    role = spec["agents"]["search"]
    role.update(controls=["read_source"], tools=[])
    reader = Control(project, spec, "search", tmp_path)
    assert list(reader.tools) == ["read"]
    assert "source" in reader.tools["read"]["inputSchema"]["properties"]
    assert reader.call("read") == Control.denied()
    assert reader.call("read", provider_receipt_id="x") == Control.denied()
    assert reader.call("edit") == Control.denied()
    role["controls"] = ["read", "map_candidates", "map_summary", "map_record"]
    spec["annotations"] = {"id": "notes"}
    annotations.apply_prompts([spec], spec["annotations"])
    assert annotations.PROMPT_PREFIX not in role["prompt"]
    prompt = _prompt(spec, "", "search")
    assert "private-name" not in prompt and "private-note" not in prompt
    scoped = Control(project, spec, "search", tmp_path)
    assert scoped.call("read", source="sample") == Control.denied()
    assert scoped.call("read", input="inventory") == Control.denied()
    assert scoped.call("map_select") == Control.denied()
    assert "map_record" not in scoped.tools
    assert (
        "reference_flow" not in scoped.tools["map_summary"]["inputSchema"]["properties"]
    )
    assert set(scoped.tools) == {"read", "map_summary", "map_candidates"}
    spec["inputs"] = {"inventory": {}}
    role["controls"].append("read_input")
    assert "map_record" in descriptors(spec, "search")
    role["controls"] = []
    assert not descriptors(spec, "search")


def test_unusable_mapping_mount_is_caught_before_inference(tmp_path):
    catalog = Catalog(ROOT)
    node = catalog.nodes["mapping"]
    role = node.agents["editor"]
    role.controls = ["read", "map_record", "deliver", "read_input"]
    role.contacts = []
    node.agents = {"editor": role}
    schema = catalog.schemas["mapping"]
    with pytest.raises(ValueError, match="没有可写主稿"):
        _assignment(tmp_path, node, Plan(workflow="mapping"), schema=schema)
    with pytest.raises(ValueError, match="绑定"):
        Plan(workflow="mapping", input_kind="standard")
    role.controls = ["read", "map_record", "deliver", "read_source"]
    bound = _assignment(
        tmp_path,
        node,
        Plan(workflow="mapping"),
        schema=schema,
        sources=[{"id": "sample", "name": "file.json"}],
    )
    assert "map_record" in bound["agents"]["editor"]["actions"]
    assert bound["agents"]["editor"]["read_targets"] == ["draft", "source"]
    assert "inspect_schema" not in _prompt(dict(bound, key="mapping"), "", "editor")


def test_old_plan_cannot_hide_another_node(tmp_path):
    define(tmp_path / ".local", {"unit": dict(tools=["read", "edit", "deliver"])})
    directory = tmp_path / ".local/harness/workflows"
    directory.mkdir()
    (directory / "balance.yaml").write_text(
        "id: balance\ntitle: Earlier\ntarget: other\n"
    )
    with pytest.raises(ValueError, match="冲突"):
        Catalog(tmp_path)


def test_three_public_nodes_share_the_same_group_names_and_selective_grants():
    from backend.lca import tool_groups

    catalog = Catalog(ROOT)
    active = catalog.public()["nodes"]
    assert {node["id"] for node in active} == {"foreground", "model", "impact_analysis"}
    groups = set()
    for node in active:
        key = node["id"]
        assigned = _assignment(
            ROOT,
            catalog.nodes[key],
            Plan(workflow=key),
            schema=catalog.schemas[key],
            sources=[dict(id="source-a")],
        )
        for actor, role in assigned["agents"].items():
            prompt = role["prompt"]
            assert prompt.count(catalog.nodes[key].description) == 1
            assert "只读获准资料" not in prompt and "分歧列入缺口" not in prompt
            operations = role["operations"]
            assert len(operations) == len(set(operations))
            assert "reader.read" in operations and "schema.read" in operations
            assert not any(
                t in role["prompt"]
                for t in ("harness_control", "map_record", "file_reader", "map_select")
            )
            assert ("workflow.deliver" in operations) == (
                actor == assigned["delivery"]["by"]
            )
            assert ("openlca.build_model" in operations) == (
                key == "model" and actor == "editor"
            )
            groups.update(op.split(".")[0] for op in operations)
    assert groups == {
        "reader",
        "schema",
        "workflow",
        "calculation",
        "mapping",
        "openlca",
    }
    for invalid in (
        {"reader": ["pdf"]},
        {"schema": ["map_record"]},
        {"file_reader": ["read"], "reader": ["read"]},
    ):
        with pytest.raises(ValueError):
            tool_groups.compile_groups(invalid)


def test_grouped_reader_is_bound_once_and_does_not_grant_draft_access():
    from backend.lca import tool_groups

    role = dict(controls=["read_source"], tools=[], grouped=True)
    spec = dict(
        agents={"r": role}, delivery={"by": "writer"}, sources=[dict(id="source-a")]
    )
    tools = descriptors(spec, "r")
    assert tool_groups.offered_controls(role, tools) == {}
    assert tool_groups.routes(role, tools) == {"file_reader.read": "reader.read"}
    prompt = _prompt(spec, "读原件", "r")
    assert "source-a" in prompt and "主稿" not in prompt
    role["controls"] = ["read_receipt"]
    assert _prompt(spec, "查回执", "r") == "查回执"
    role["controls"] = ["read_source"]
    spec["sources"] = []
    assert not tool_groups.routes(role, descriptors(spec, "r"))
    role["controls"] = ["read_receipt"]
    tools = descriptors(spec, "r")
    read = tool_groups.offered_controls(role, tools)["read"]
    assert (
        "主稿" not in read["description"]
        and "source" not in read["inputSchema"]["properties"]
    )


def test_feedback_only_rewrites_help_and_limits_failures():
    from backend.lca.tool_groups import feedback, hint

    assert (
        hint("请 read()，再尝试 map_record。")
        == "请 schema.read()，再尝试 mapping.record。"
    )
    assert (
        hint("schema.read() mapping.record 记录") == "schema.read() mapping.record 记录"
    )
    denied = Control.denied()
    assert feedback("read", denied) == denied
    rows = [dict(path=f"/{i}", message="请核对单位。") for i in range(9)]
    result = feedback(
        "validate", dict(ok=True, valid=False, errors=rows, data={"next": "map_record"})
    )
    assert (
        len(result["errors"]) == 3
        and result["error_count"] == 9
        and "/0" in result["tips"]
    )
    assert result["data"]["next"] == "map_record"
