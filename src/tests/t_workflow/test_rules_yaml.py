"""YAML rules / spec packages, {{var}} templating, error locations, inject_when gates."""
from __future__ import annotations

import pytest

from backend.workflow.config import ConfigError, load_global_rules, load_node, load_rule, load_spec, render
from backend.workflow.inject import Injector
from tests.t_workflow.conftest import REPO, make_workflow, write_yaml


def test_real_harness_rules_and_specs_load():
    rules = load_global_rules(REPO)
    assert [r.order for r in rules] == sorted(r.order for r in rules)
    text = "\n".join(r.prompt for r in rules)
    assert "{{" not in text and "中文" in text and "202606-harness-agent-LCA" in text
    for folder in ("lca", "delivery"):
        for p in (REPO / "harness/rules" / folder).glob("*.yaml"):
            load_rule(REPO, str(p.relative_to(REPO / "harness")))
    assert not (REPO / "harness/rules/delivery/status.yaml").exists()  # D6: exits are host code
    assert load_rule(REPO, "rules/delivery/provenance.yaml").inject_when is None
    for spec in ("lca-analysis", "lca-bom", "lca-mapping", "lca-report"):
        assert load_spec(REPO, spec).prompt_template.strip()
    assert load_spec(REPO, "lca-bom").outputs["bom_json"]["role"] == "authority"


def test_undefined_variable_names_file_and_variable(wf_root):
    write_yaml(wf_root / "harness/rules/global/50-x.yaml", {"title": "x", "prompt": "用 {{nope}} 写"})
    with pytest.raises(ConfigError, match=r"50-x\.yaml.*\{\{nope\}\}"):
        load_global_rules(wf_root)
    assert render("a {{ language }}", "f", {"language": "中文"}) == "a 中文"


def test_yaml_error_reports_file_and_line(wf_root):
    bad = wf_root / "harness/rules/global/60-bad.yaml"
    bad.write_text("title: ok\nprompt: |\n  fine\nbroken: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"60-bad\.yaml:\d+:\d+"):
        load_global_rules(wf_root)


def test_enabled_order_and_inject_when_kind(wf_root):
    g = wf_root / "harness/rules/global"
    write_yaml(g / "70-off.yaml", {"title": "关", "enabled": False, "prompt": "OFF-RULE"})
    write_yaml(g / "71-rev.yaml", {"title": "审", "order": 1, "inject_when": {"kind": "reviewer"},
                                   "prompt": "REVIEW-ONLY"})
    make_workflow(wf_root, "t-wf", ["a"])
    node = load_node(wf_root, "t-wf", "a")
    inj = Injector(wf_root)
    ex, rv, orch = inj.system(node, "writer"), inj.system(node, "reviewer"), inj.system(node, "orchestrator")
    assert "OFF-RULE" not in ex and "OFF-RULE" not in rv
    assert "REVIEW-ONLY" in rv and "REVIEW-ONLY" not in ex and "REVIEW-ONLY" not in orch
    assert rv.index("红线") < rv.index("REVIEW-ONLY") < rv.index("语言")  # order 0 < 1 < 10
