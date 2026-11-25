"""P0 提示词快照：两次生成逐字节一致，并与入库基线匹配。"""
from __future__ import annotations

import copy
import filecmp
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.tools.shared.spec_runtime.binding import _binding_hash

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "src/scripts/dev/snapshot_prompts.py"
COMMITTED = REPO / "src/tests/snapshots/head-50662373"
COMMITTED_BINDINGS = COMMITTED / "spec_binding"

# P5：两角色 / 三角色 reviewer·orchestrator 允许的唯一新增句（规则 30-submit-writer / 31·32）
TWO_ROLE_SYSTEM_EXTRA = "可用取值以工具描述中的出边枚举为准。"

_THREE_ROLE_WRITER_BINDINGS = frozenset(
    {
        "bom-extract-02__bom-extract-02__executor__attempt1.json",
        "bom-extract-03__bom-extract-03__executor__attempt1.json",
        "bom-extract-04__bom-extract-04__executor__attempt1.json",
        "fixture-trio__fixture-trio__executor__attempt1.json",
        "lci-mapping-04__lci-mapping-04__executor__attempt1.json",
        "lci-triage-04__lci-triage-04__executor__attempt1.json",
    }
)

_THREE_ROLE_WRITER_SYSTEMS = frozenset(
    n.replace(".json", "__system.txt") for n in _THREE_ROLE_WRITER_BINDINGS
)

_WRITING_HANDOFF_OUTCOMES = {
    "done": {"required": ["summary", "artifacts"]},
    "blocked": {"required": ["reason"]},
}

_SUBMIT_WRITER_BLOCK = """# 交卷（写作者）
- 产物交付与结案**必须**调用 `mcp__submit__submit`（MCP 交卷）。写完 claims 等交付物后立刻 `mcp__submit__submit`；不要只落盘不交卷。可用取值以工具描述中的出边枚举为准。
- `mcp__submit__submit` 的 `artifacts`：**必须是 JSON 数组**（真 array），**禁止**先序列化成字符串再传入（否则 schema 报 `artifacts: must be array`）。
- 对比：`write` / `edit` 的 `content` 仍须是 **string**（对象先序列化成文本）——两条不要写反。
- 执行者：`status=done|blocked|redo_upstream` + 对应字段（`done` 时含 `summary` 与 `artifacts`）。未用到的参数省略，不要传 null。
"""

_F1_ROLE_LINE = (
    "- 写完后调用 `mcp__submit__submit`，以 `done`（`summary` + `artifacts`）交回编排者；"
    "受阻用 `blocked`（`reason` ≥20 字）。"
)
_F1_ROLE_OLD = (
    "- **不要调用 `mcp__submit__submit`**（本角色无交卷）；"
    "写完文件后结束本回合，由审核者 / 编排者继续。"
)
_F1_ROLE_OLD_SHORT = "本角色无交卷，不调用 mcp__submit__submit；写完结束回合。"
_F1_ROLE_LINE_INLINE = (
    "写完后调用 `mcp__submit__submit`，以 `done`（`summary` + `artifacts`）交回编排者；"
    "受阻用 `blocked`（`reason` ≥20 字）。"
)
_FIXTURE_ROLE_OLD = "- 本角色无交卷；写完结束本回合即可。"
_FIXTURE_ROLE_NEW = "- 写完后调用 `mcp__submit__submit` 以 `done` 交回编排者。"
_TOOLS_OLD = (
    "- 文件工具：read、ls、grep、find、write、edit；"
    "本角色无交卷；写完产物后结束本回合即可（不要调用 mcp__submit__submit）。"
)
_TOOLS_NEW = "- 文件工具：read、ls、grep、find、write、edit；完成时调用 mcp__submit__submit。"

_NO_SUBMIT_PHRASES = (
    "无交卷",
    "不调用 mcp__submit__submit",
    "不要调用 `mcp__submit__submit`",
)

_LEGACY_SUBMIT = "mcp__submit__submit"
_WORK_SUBMIT = "mcp__harness_work__submit"
_USER_SUBMIT_TOOL_FILES = frozenset({"bom-extract-01__bom-extract-01__executor__attempt1__user.txt"})

_ORCHESTRATOR = "__orchestrator__"


def _normalize_snapshot_ws_prefix(text: str) -> str:
    recorded = "/home/yuandu/Programming/wt-spec-unified-20261124/.local/spec-v21-impl/snapshot-ws/"
    return text.replace(f"{REPO}/.local/spec-v21-impl/snapshot-ws/", recorded)


def _workflow_prefix(name: str) -> str:
    parts = name.split("__")
    return f"{parts[0]}__{parts[1]}" if len(parts) >= 2 else parts[0]


def _orch_snapshot_exists(prefix: str) -> bool:
    return any(
        p.name.startswith(f"{prefix}__") and _ORCHESTRATOR in p.name
        for p in COMMITTED.iterdir()
        if p.is_file()
    )


def _pair_workflow(prefix: str) -> bool:
    if _orch_snapshot_exists(prefix):
        return False
    names = {p.name for p in COMMITTED.iterdir() if p.is_file()}
    return any(f"{prefix}__executor__" in n for n in names) and any(
        f"{prefix}__reviewer__" in n for n in names
    )


def _is_two_role_prompt(name: str, *, user: bool) -> bool:
    if _ORCHESTRATOR in name:
        return False
    if not name.endswith("__user.txt" if user else "__system.txt"):
        return False
    if "__executor__" not in name and "__reviewer__" not in name:
        return False
    return _pair_workflow(_workflow_prefix(name))


def _is_two_role_binding(name: str) -> bool:
    if not name.endswith(".json") or _ORCHESTRATOR in name:
        return False
    if "__executor__" not in name and "__reviewer__" not in name:
        return False
    return _pair_workflow(_workflow_prefix(name))


def _is_trio_family(name: str) -> bool:
    prefix = _workflow_prefix(name.replace("__system.txt", "").replace("__user.txt", "").replace(".json", ""))
    return _orch_snapshot_exists(prefix)


def _run_snapshot(out: Path, *, legacy: bool = False) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("HARNESS_WORK_SERVER", None)
    if legacy:
        env["HARNESS_WORK_SERVER"] = "legacy_submit"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )


def _binding_names(root: Path) -> list[str]:
    folder = root / "spec_binding"
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.glob("*.json"))


def _strip_two_role_whitelist(text: str) -> str:
    return text.replace(TWO_ROLE_SYSTEM_EXTRA, "")


_SPEC_HASH_KEYS = frozenset({"package_hash", "rules_hash"})


def _strip_retired_hashes_from_baseline(doc: dict) -> dict:
    d = copy.deepcopy(doc)
    spec = d.get("spec")
    if isinstance(spec, dict):
        for key in _SPEC_HASH_KEYS:
            spec.pop(key, None)
    return d


def _assert_fresh_binding_has_no_retired_hashes(doc: dict, name: str) -> None:
    spec = doc.get("spec")
    if isinstance(spec, dict):
        for key in _SPEC_HASH_KEYS:
            if key in spec:
                pytest.fail(f"fresh spec_binding must not contain spec.{key}: {name}")


def _binding_diff_message(committed: dict, fresh: dict) -> str:
    keys = sorted(set(committed) | set(fresh))
    parts = [k for k in keys if committed.get(k) != fresh.get(k)]
    return "fields differ: " + ", ".join(parts[:12])


def _recompute_binding_hash(doc: dict) -> str:
    schema = (doc.get("tool") or {}).get("input_schema") or doc.get("input_schema")
    body = {
        "route_field": doc["route_field"],
        "outcomes": doc["outcomes"],
        "input_schema": schema,
        "spec_id": doc["spec"]["id"],
    }
    return _binding_hash(body)


def _assert_three_role_writer_binding(fresh: dict, name: str) -> None:
    schema = fresh["tool"]["input_schema"]
    status = schema["properties"]["status"]
    assert status["enum"] == ["blocked", "done"], name
    assert schema["required"] == ["status"], name
    assert fresh["outcomes"] == _WRITING_HANDOFF_OUTCOMES, name
    assert fresh["binding_hash"] == _recompute_binding_hash(fresh), name


def _assert_writer_binding_rest_matches_baseline(baseline: dict, fresh: dict, name: str) -> None:
    for key in ("protocol", "agent", "node_id", "route_field"):
        if baseline.get(key) != fresh.get(key):
            pytest.fail(f"{name}: {key} drift")
    if baseline.get("spec") != fresh.get("spec"):
        pytest.fail(f"{name}: spec drift; {_binding_diff_message(baseline, fresh)}")
    tool_b, tool_f = baseline.get("tool") or {}, fresh.get("tool") or {}
    if tool_b.get("name") != tool_f.get("name"):
        pytest.fail(f"{name}: tool.name drift")


def _inject_submit_writer_block(text: str) -> str:
    if "# 交卷（写作者）" in text:
        return text
    if "指出冲突。" in text:
        needle = "- 知识库与计划冲突时，以计划为准，并在交付说明中指出冲突。\n\n"
        return text.replace(needle, needle + _SUBMIT_WRITER_BLOCK + "\n", 1)
    needle = "- 它不会出现在提示词里"
    if needle in text:
        return text.replace(needle, _SUBMIT_WRITER_BLOCK + "\n" + needle, 1)
    short_kb = (
        "# 知识库\n- `harness/knowledge/` 存放用户上传的参考资料（如案例研究、数据说明），只读。\n\n"
    )
    if short_kb in text:
        return text.replace(short_kb, short_kb + _SUBMIT_WRITER_BLOCK + "\n", 1)
    return text


def _baseline_executor_system_expected(committed: str, name: str) -> str:
    t = _inject_submit_writer_block(committed)
    t = t.replace(_F1_ROLE_OLD, _F1_ROLE_LINE)
    t = t.replace(_F1_ROLE_OLD_SHORT, _F1_ROLE_LINE_INLINE)
    if "fixture-trio" in name:
        t = t.replace(_FIXTURE_ROLE_OLD, _FIXTURE_ROLE_NEW)
    t = t.replace(_TOOLS_OLD, _TOOLS_NEW)
    return t


def _compare_system_prompt(name: str, committed: str, fresh: str) -> None:
    if name in _THREE_ROLE_WRITER_SYSTEMS:
        expected = _baseline_executor_system_expected(committed, name)
        if fresh != expected:
            pytest.fail(f"three-role writer system drift: {name}")
        return
    if _is_two_role_prompt(name, user=False):
        assert fresh.count(TWO_ROLE_SYSTEM_EXTRA) == 1, name
        assert _strip_two_role_whitelist(fresh) == committed, name
        return
    if name.endswith("__system.txt") and (
        _ORCHESTRATOR in name
        or ("__reviewer__" in name and _is_trio_family(name))
        or ("__executor__" in name and committed != fresh and _strip_two_role_whitelist(fresh) == committed)
    ):
        assert fresh.count(TWO_ROLE_SYSTEM_EXTRA) == 1, name
        assert _strip_two_role_whitelist(fresh) == committed, name
        return
    if name.endswith("__system.txt") and "__executor__" in name and _is_trio_family(name):
        pytest.fail(f"unexpected trio executor system not in writer whitelist: {name}")
    if committed != fresh:
        pytest.fail(f"snapshot system drift: {name}")


def test_spec_binding_generation_is_deterministic(tmp_path: Path):
    a, b = tmp_path / "gen_a", tmp_path / "gen_b"
    for out in (a, b):
        proc = _run_snapshot(out)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    left, right = _binding_names(a), _binding_names(b)
    assert left == right
    for name in left:
        assert filecmp.cmp(a / "spec_binding" / name, b / "spec_binding" / name, shallow=False), name


@pytest.mark.skipif(not COMMITTED_BINDINGS.is_dir(), reason="committed spec_binding missing")
def test_spec_binding_matches_committed_baseline(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out, legacy=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    committed, fresh = _binding_names(COMMITTED), _binding_names(out)
    assert committed == fresh
    for name in committed:
        baseline = _strip_retired_hashes_from_baseline(
            json.loads((COMMITTED_BINDINGS / name).read_text(encoding="utf-8"))
        )
        fresh_doc = json.loads((out / "spec_binding" / name).read_text(encoding="utf-8"))
        assert fresh_doc["tool"]["name"] == "submit", name
        _assert_fresh_binding_has_no_retired_hashes(fresh_doc, name)
        if name in _THREE_ROLE_WRITER_BINDINGS:
            _assert_three_role_writer_binding(fresh_doc, name)
            _assert_writer_binding_rest_matches_baseline(baseline, fresh_doc, name)
            continue
        if baseline != fresh_doc:
            role = "two-role" if _is_two_role_binding(name) else "spec_binding"
            pytest.fail(f"{role} drift: {name}; {_binding_diff_message(baseline, fresh_doc)}")


def test_snapshot_generation_is_deterministic(tmp_path: Path):
    a, b = tmp_path / "gen_a", tmp_path / "gen_b"
    for out in (a, b):
        proc = _run_snapshot(out)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    left = sorted(f.name for f in a.iterdir() if f.is_file())
    right = sorted(f.name for f in b.iterdir() if f.is_file())
    assert left == right
    for name in left:
        assert filecmp.cmp(a / name, b / name, shallow=False), name


@pytest.mark.skipif(not COMMITTED.is_dir(), reason="committed snapshot tree missing")
def test_snapshot_matches_committed_baseline(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out, legacy=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    committed_names = {p.name for p in COMMITTED.iterdir() if p.is_file()}
    fresh_names = {p.name for p in out.iterdir() if p.is_file()}
    assert committed_names == fresh_names
    for name in sorted(committed_names):
        if name in ("submit_schema_artifact.json", "submit_schema_verdict.json"):
            assert filecmp.cmp(COMMITTED / name, out / name, shallow=False), name
            continue
        if name.endswith("__user.txt"):
            fresh = (out / name).read_bytes().decode("utf-8")
            assert _normalize_snapshot_ws_prefix(fresh).encode("utf-8") == (COMMITTED / name).read_bytes(), name
            continue
        if name.endswith("__system.txt"):
            _compare_system_prompt(
                name,
                (COMMITTED / name).read_text(encoding="utf-8"),
                (out / name).read_text(encoding="utf-8"),
            )
            continue
        if not filecmp.cmp(COMMITTED / name, out / name, shallow=False):
            pytest.fail(f"snapshot drift: {name}")


@pytest.mark.skipif(not COMMITTED.is_dir(), reason="committed snapshot tree missing")
def test_two_role_system_whitelist_sentence_only(tmp_path: Path):
    out = tmp_path / "fresh"
    proc = _run_snapshot(out, legacy=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in sorted(
        f.name for f in out.iterdir() if f.is_file() and _is_two_role_prompt(f.name, user=False)
    ):
        c = COMMITTED / name
        f = out / name
        assert f.read_text(encoding="utf-8").count(TWO_ROLE_SYSTEM_EXTRA) == 1
        assert _strip_two_role_whitelist(f.read_text(encoding="utf-8")) == c.read_text(encoding="utf-8")


@pytest.mark.skipif(not COMMITTED.is_dir(), reason="committed snapshot tree missing")
def test_fresh_system_prompts_no_no_submit_contradiction(tmp_path: Path):
    """F6: 新鲜 system 不得再宣称本角色无交卷 / 勿调用 submit。"""
    out = tmp_path / "fresh"
    proc = _run_snapshot(out)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for path in sorted(out.glob("*__system.txt")):
        text = path.read_text(encoding="utf-8")
        for phrase in _NO_SUBMIT_PHRASES:
            assert phrase not in text, f"{path.name} contains {phrase!r}"


def test_default_mode_differs_from_legacy_only_by_tool_name(tmp_path: Path):
    legacy, default = tmp_path / "legacy", tmp_path / "default"
    for out in (legacy, default):
        proc = _run_snapshot(out, legacy=(out == legacy))
        assert proc.returncode == 0, proc.stdout + proc.stderr

    def inventory(folder):
        return {p.relative_to(folder) for p in folder.rglob("*") if p.is_file()}

    files = inventory(default)
    assert files == inventory(legacy) == inventory(COMMITTED)
    users = {p.name for p in files if p.name.endswith("__user.txt")}
    assert len(users) == 50 and _USER_SUBMIT_TOOL_FILES <= users
    assert sum(p.name.endswith("__system.txt") for p in files) == 50
    for path in sorted(files):
        current = (default / path).read_bytes()
        fallback = (legacy / path).read_bytes()
        if path.name.endswith(("__system.txt", "__user.txt")):
            text = current.decode("utf-8")
            assert _LEGACY_SUBMIT not in text, path
            assert "{{submit_tool}}" not in text, path
            for forbidden in _NO_SUBMIT_PHRASES:
                assert forbidden not in text, (path, forbidden)
                assert forbidden.replace(_LEGACY_SUBMIT, _WORK_SUBMIT) not in text, path
            if path.name.endswith("__system.txt") or path.name in _USER_SUBMIT_TOOL_FILES:
                assert _WORK_SUBMIT in text, path
                current = current.replace(_WORK_SUBMIT.encode(), _LEGACY_SUBMIT.encode())
            else:
                assert _WORK_SUBMIT not in text, path
        assert current == fallback, path
