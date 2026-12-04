"""Submit evaluate kernel (§3.6.3 steps 1–11)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import jsonschema

from backend.workflow.outcome_effects import OUTCOME_FLAGS, REVIEW_REJECT

from harness.tools.shared.spec_runtime.api import CheckContext, Finding, ReviewView
from harness.tools.shared.spec_runtime.binding import SpecBinding
from harness.tools.shared.spec_runtime.forms import run_form_checks

if TYPE_CHECKING:
    from backend.workflow.config import Produce

ErrorClass = Literal["none", "protocol", "gate"]
Mode = Literal["tool", "host"]
_ARRAY_FIELDS = ("artifacts", "issues")
_REV = re.compile(r"\.rev\d+(?=\.|/|$)")


@dataclass
class Decision:
    ok: bool
    error_class: ErrorClass
    findings: list[Finding] = field(default_factory=list)
    outcome: str | None = None
    edge: str | None = None
    form: str | None = None
    flags: dict[str, bool] = field(default_factory=dict)
    patch: dict[str, Any] = field(default_factory=dict)
    gate_digest: str = ""
    outputs_digest: str = ""


_ENVELOPE_FIELDS = {"submitted_at", "agent", "spec_id", "spec_version", "binding_hash", "protocol", "gate_digest"}


def archived_payload(raw: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in raw.items() if key not in _ENVELOPE_FIELDS}


def coerce_stringified_arrays(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    for key in _ARRAY_FIELDS:
        value = out.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text.startswith("["):
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list):
            out[key] = parsed
    return out


def outside_outcome_fields(binding: SpecBinding, payload: dict[str, Any]) -> list[str]:
    """Known submit fields sent with a route that does not use them (dropped with a warning).

    Unknown keys still fail the schema; ``forbidden`` keys still reject.
    """
    route = binding.route_field
    route_value = payload.get(route)
    if not isinstance(route_value, str) or route_value not in binding.outcomes:
        return []
    meta = binding.outcomes[route_value]
    allowed = {route, *(meta.get("required") or []), *(meta.get("optional") or [])}
    forbidden = set(meta.get("forbidden") or [])
    properties = binding.input_schema.get("properties") or {}
    return sorted(key for key in payload if key in properties and key not in allowed and key not in forbidden)


def normalize_submit_payload(
    binding: SpecBinding, raw_submit: dict[str, Any], *, mode: Mode = "host",
) -> dict[str, Any]:
    payload = coerce_stringified_arrays(archived_payload(raw_submit) if mode == "host" else raw_submit)
    route = binding.route_field
    route_value = payload.get(route)
    if not isinstance(route_value, str) or route_value not in binding.outcomes:
        return payload
    forbidden = binding.outcomes[route_value].get("forbidden") or []
    properties = binding.input_schema.get("properties") or {}
    outside = set(outside_outcome_fields(binding, payload))
    return {
        key: value for key, value in payload.items()
        if key not in outside
        and not (key != route and key in properties and key not in forbidden and value in (None, "", []))
    }


def _norm(entry: str, root: str) -> str:
    p = entry.strip()
    if root and p.startswith(root.rstrip("/") + "/"):
        p = p[len(root.rstrip("/")) + 1 :]
    for pre in (
        "./",
        "workspace/artifacts/",
        "artifacts/",
        "workspace/runs/_run/artifacts/",
        "runs/_run/artifacts/",
    ):
        if p.startswith(pre):
            p = p[len(pre) :]
    return p.strip("/")


def _produce_errors(produces: list[dict]) -> list[str]:
    errors: list[str] = []
    for item in produces:
        path = Path(item["path"])
        if path.suffix:
            if not path.is_file() or path.stat().st_size == 0:
                errors.append(f"缺少交付物或为空：{path}")
                continue
            schema = item.get("schema")
            if schema and path.suffix == ".json":
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    errors.append(f"{path} 不是合法 JSON：{exc}")
                    continue
                for err in list(jsonschema.Draft202012Validator(schema).iter_errors(data))[:10]:
                    loc = "/".join(str(p) for p in err.absolute_path) or "(根)"
                    errors.append(f"{path.name} {loc}: {err.message}")
        elif not path.is_dir() or not any(path.rglob("*")):
            errors.append(f"缺少交付目录或为空：{path}")
    return errors


def _route_edge(routes: list[dict], route_value: str | None) -> str | None:
    if route_value is None:
        return None
    for item in routes or []:
        if not isinstance(item, dict):
            continue
        if item.get("when") == route_value:
            return str(item.get("to") or "")
    return None


def _outcome_flags(meta: dict[str, Any] | None) -> dict[str, bool]:
    meta = meta or {}
    return {key: bool(meta.get(key)) for key in OUTCOME_FLAGS}


@dataclass(frozen=True)
class _NodeView:
    id: str
    rev: int
    produces: tuple[Produce, ...]

    @property
    def run_key(self) -> str:
        return f"{self.id}@rev{self.rev}" if self.rev else self.id


def _restore_node(ctx: dict, root: Path) -> None:
    from backend.workflow.config import Produce
    from harness.tools.shared.spec_runtime.submit_tool import trusted_spec

    produces = tuple(Produce.model_validate(item) for item in ctx["node_produces"])
    specs = {}
    for prod in produces:
        path = Path(prod.path)
        if path.is_absolute() or not path.parts or ".." in path.parts:
            raise ValueError(f"invalid produce path: {prod.path!r}")
        if prod.spec:
            specs[prod.spec] = trusted_spec(root, Path(prod.spec).name)
    ctx["node"] = _NodeView(ctx["node_id"], ctx["node_rev"], produces)
    ctx["specs"] = specs


def _build_check_ctx(
    ctx: dict[str, Any], binding: SpecBinding, outcome: str, payload: dict, *, escape: bool
) -> CheckContext:
    root = ctx.get("repo_root")
    workspace = ctx.get("workspace")
    node = ctx.get("node")
    if root is None or workspace is None or node is None:
        raise ValueError("missing submit check context")
    from backend.workflow import checks as _wf_checks
    from harness.tools.shared.spec_runtime.forms import workspace_output_readers

    form = binding.spec.form or "workspace"
    spec = binding.spec
    specs = ctx.get("specs") or {}
    readers = workspace_output_readers(Path(workspace), node, spec, escape=escape) if form == "workspace" else {}
    review_raw = ctx.get("review") or {}
    if isinstance(review_raw, dict):
        review = ReviewView(
            status=review_raw.get("status"),
            mode=str(review_raw.get("mode") or "review"),
            target_digest=str(review_raw.get("target_digest") or ""),
            approved_digest=review_raw.get("approved_digest"),
        )
    else:
        review = review_raw if isinstance(review_raw, ReviewView) else None
    return CheckContext(
        mode=ctx.get("mode") or "host",
        repo_root=Path(root),
        purpose=ctx.get("purpose", "submit"),
        workspace=Path(workspace),
        artifacts_root=Path(ctx.get("artifacts_root") or Path(workspace) / "artifacts"),
        node=node,
        spec=spec,
        specs=specs,
        outputs=readers,
        outcome=outcome,
        submit=payload,
        outputs_digest=str(ctx.get("outputs_digest") or ""),
        escape=escape,
        pending_redo=ctx.get("pending_redo"),
        review=review,
        review_approve_fn=ctx.get("review_approve_fn") or _wf_checks.review_claims_gate_errors,
    )


def evaluate(
    binding: SpecBinding,
    raw_submit: dict[str, Any],
    context: dict[str, Any] | None = None,
    *,
    check_files: bool = True,
    mode: Mode | None = None,
    agent: str = "",
    submit_sha256: str = "",
    repo_root: Path | None = None,
    purpose="submit",
) -> Decision:
    ctx = dict(context or {})
    if repo_root is None and isinstance(ctx.get("repo_root"), Path):
        repo_root = ctx["repo_root"]
    # The legacy comparison API has no work context and explicitly disables files.
    # An explicit host/tool evaluation always runs its checks, even with check_files=False.
    live_context = mode is not None or check_files or ctx.get("protocol") == 3 or repo_root is not None
    mode = mode or "host"
    ctx["purpose"] = purpose
    ctx["mode"] = mode
    ctx["repo_root"] = repo_root
    findings: list[Finding] = []
    pre = coerce_stringified_arrays(archived_payload(raw_submit) if mode == "host" else raw_submit)
    dropped_fields = outside_outcome_fields(binding, pre)
    payload = normalize_submit_payload(binding, raw_submit, mode=mode)
    route = binding.route_field
    route_value = payload.get(route)
    form = binding.spec.form or "receipt"
    routes = list(ctx.get("routes") or [])
    edge_to = _route_edge(routes, str(route_value) if route_value is not None else None)

    if route_value is not None and (not isinstance(route_value, str) or route_value not in binding.outcomes):
        allowed = sorted(binding.outcomes.keys())
        findings.append(
            Finding(
                "route_not_allowed",
                "protocol",
                f"{route} 必须是 {' | '.join(allowed)} 之一（收到 {route_value!r}）",
            )
        )
        return Decision(
            ok=False,
            error_class="protocol",
            findings=findings,
            outcome=str(route_value),
            edge=edge_to,
            form=form,
        )
    outcome_meta = binding.outcomes.get(route_value)
    schema = binding.input_schema
    try:
        jsonschema.Draft202012Validator(schema).validate(payload)
    except jsonschema.ValidationError as exc:
        path = "/".join(str(p) for p in exc.absolute_path) or route
        findings.append(Finding("outcome_field_missing", "protocol", f"{path}: {exc.message}"))
    flags = _outcome_flags(outcome_meta)
    if not findings and isinstance(outcome_meta, dict):
        for key in outcome_meta.get("required") or []:
            if key not in payload or payload[key] in (None, "", []):
                findings.append(Finding("outcome_field_missing", "protocol", f"缺少必填字段 {key}"))
        for key in outcome_meta.get("forbidden") or []:
            if key in payload:
                findings.append(Finding("outcome_field_forbidden", "protocol", f"禁止字段 {key}"))
    if binding.spec.format not in ("legacy", "package"):
        findings.append(Finding("unknown_format", "protocol", f"unsupported spec format {binding.spec.format!r}"))
    if not findings and outcome_meta is not None:
        allowed = {route, *outcome_meta.get("required", []), *outcome_meta.get("optional", [])}
        for key in sorted(payload.keys() - allowed):
            findings.append(Finding("outcome_field_missing", "protocol", f"{key}: field outside outcome"))
        minimums = {}
        if (flags["escape"] or binding.spec.format == "legacy") and "reason" in (outcome_meta.get("required") or []):
            minimums["reason"] = 20
        if flags["redo_request"]:
            minimums.update(evidence=20, requested_change=10)
        for key, minimum in minimums.items():
            if not isinstance(payload.get(key), str) or len(payload[key]) < minimum:
                findings.append(Finding("outcome_field_missing", "protocol", f"{key}: minimum length {minimum}"))
        if outcome_meta.get("review") == REVIEW_REJECT:
            issues = payload.get("issues")
            if not isinstance(issues, list) or not issues or any(
                not isinstance(item, dict) or not all(
                    isinstance(item.get(k), str) and item[k].strip() for k in ("where", "problem", "expected")
                ) for item in issues
            ):
                findings.append(Finding("outcome_field_missing", "protocol", "issues: 缺少具体的问题、位置或预期"))
    if route_value is None:
        findings.append(Finding("outcome_field_missing", "protocol", f"{route} required"))
    elif outcome_meta is None:
        allowed = sorted(binding.outcomes.keys())
        findings.append(
            Finding("route_not_allowed", "protocol", f"{route} 必须是 {' | '.join(allowed)} 之一（收到 {route_value!r}）")
        )
    error_class: ErrorClass = "protocol" if findings else "none"
    root = str(ctx.get("artifacts_root") or "")
    covers_outputs = (route_value == "done" if binding.spec.format == "legacy"
                      else "artifacts" in payload or "artifacts" in (outcome_meta or {}).get("required", []))
    if not findings and covers_outputs and not flags.get("delivers"):
        given = {_norm(a, root) for a in (payload.get("artifacts") or [])}
        for prod in ctx.get("produces") or []:
            rel = _norm(prod["path"], root)
            if rel not in given and not any(g == rel or g.startswith(rel + "/") for g in given):
                findings.append(Finding("artifacts_incomplete", "gate", f"artifacts 必须列出全部交付物：缺少 {rel}"))
        if check_files:
            for msg in _produce_errors(ctx.get("produces") or []):
                findings.append(Finding("produce_invalid", "gate", msg))
    if not findings and route_value == "redo_upstream" and binding.route_field == "status":
        targets: dict[str, list[str]] = ctx.get("redo_targets") or {}
        target = payload.get("target_node")
        if target not in targets:
            findings.append(
                Finding(
                    "redo_target_invalid",
                    "gate",
                    f"target_node {target!r} 不可回溯：只能是本次运行中位于当前节点之前且允许回溯的节点 "
                    f"({', '.join(targets) or '无'})",
                )
            )
        else:
            want = _REV.sub("", _norm(str(payload.get("artifact") or ""), root))
            art_raw = payload.get("artifact")
            if want not in targets[target]:
                findings.append(
                    Finding(
                        "redo_artifact_invalid",
                        "gate",
                        f"artifact {art_raw!r} 不是 {target} 的交付物 ({', '.join(targets[target])})",
                    )
                )
    if not findings and binding.route_field == "verdict":
        last = ctx.get("executor_last") or {}
        if not isinstance(last, dict):
            last = {}
        if route_value == "approve_redo_upstream" and last.get("status") != "redo_upstream":
            findings.append(
                Finding("redo_not_requested", "gate", "approve_redo_upstream 只能在执行者最近一次提交为 redo_upstream 时使用")
            )
        if route_value == "approve" and last.get("status") == "redo_upstream":
            findings.append(
                Finding("approve_while_redo_pending", "gate", "执行者请求回溯上游：只能 approve_redo_upstream / reject / terminate")
            )
    if findings and error_class == "none":
        error_class = "gate"

    # --- steps 6–11 (gate path continues when protocol clean) ---
    if not findings and live_context and repo_root is not None and ctx.get("node") is None:
        try:
            _restore_node(ctx, repo_root)
            from harness.tools.shared.spec_runtime.digest import outputs_digest

            ctx["outputs_digest"] = outputs_digest(Path(ctx["workspace"]), ctx["node"], ctx["specs"])
        except (ValueError, TypeError, KeyError, OSError) as exc:
            findings.append(Finding("check_crashed", "gate", f"invalid work context: {exc}"))
    if not findings and isinstance(outcome_meta, dict):
        findings.extend(
            run_form_checks(form, outcome_meta=outcome_meta, payload=payload, ctx=ctx, check_files=check_files)
        )
    check_ctx = None
    warnings = [
        Finding("outcome_field_dropped", "warn",
                f"{key}: 不属于 {route}={route_value} 的字段，已忽略（不计拒收）")
        for key in dropped_fields
    ]
    # File-free schema replay has no live node. Every protocol-3 submission has a work context.
    if not findings and live_context:
        try:
            if repo_root is None:
                raise ValueError("missing trusted repository root")
            check_ctx = _build_check_ctx(ctx, binding, str(route_value), payload, escape=flags["escape"])
            if binding.spec.format == "package":
                from harness.tools.shared.spec_runtime.receipt_checks import run_outcome_checks

                for finding in run_outcome_checks(repo_root, binding.spec, str(route_value), check_ctx):
                    (warnings if finding.severity == "warn" else findings).append(finding)
            for reader in check_ctx.outputs.values():
                findings.extend(reader.consume_mutations())
        except Exception as exc:
            findings.append(Finding("check_crashed", "gate", f"check 执行失败：{exc}"))
    gate_digest = ""
    if not findings and not flags.get("redo_request"):
        review_targets = set(ctx.get("review_target_agents") or [])
        dispatch = route_value in ("assign_reviewer", "assign_executor")
        if edge_to and edge_to in review_targets and check_ctx is not None and not dispatch:
            gate = check_ctx.node_gate(purpose="node_gate")
            gate_digest = gate.digest
            if gate.block_count > 0:
                lead = gate.items[0].msg if gate.items else "送审入口门禁未通过"
                findings.append(Finding("review_target_blocked", "gate", lead))
    if findings and error_class == "none":
        error_class = "gate"

    patch: dict[str, Any] = {}
    if not findings and isinstance(outcome_meta, dict):
        from backend.workflow.outcome_effects import plan

        state_view = {
            "review": ctx.get("review"),
            "pending_redo": ctx.get("pending_redo"),
            "outputs_digest": ctx.get("outputs_digest"),
        }
        partial = Decision(ok=True, error_class="none", outcome=str(route_value), edge=edge_to, form=form, flags=flags)
        patch = plan(state_view, partial, outcome_meta, payload, agent=agent, submit_sha256=submit_sha256)
        projected = {**state_view, **patch}
        if edge_to == "done":
            needs_review = bool(ctx.get("node_has_review_target"))
            if needs_review:
                review = projected.get("review") or {}
                digest = str(ctx.get("outputs_digest") or "")
                if review.get("status") != "approved" or review.get("approved_digest") != digest:
                    findings.append(
                        Finding(
                            "terminal_guard_failed",
                            "gate",
                            "终态守卫：需要已 approve 且产物摘要与批准摘要一致",
                        )
                    )
            if not findings and check_ctx is not None and not flags.get("escape"):
                terminal_gate = check_ctx.node_gate(purpose="terminal")
                gate_digest = terminal_gate.digest
                if terminal_gate.block_count > 0:
                    lead = terminal_gate.items[0].msg if terminal_gate.items else "终态门禁未通过"
                    findings.append(Finding("terminal_guard_failed", "gate", lead))
        if edge_to == "redo_upstream" and not projected.get("pending_redo"):
            findings.append(Finding("redo_payload_missing", "gate", "redo_upstream 需要 pending_redo"))
    if findings and error_class == "none":
        error_class = "gate"

    return Decision(
        ok=not findings,
        error_class=error_class,
        findings=findings + warnings,
        outcome=str(route_value) if route_value is not None else None,
        edge=edge_to,
        form=form,
        flags=flags,
        patch=patch,
        gate_digest=gate_digest,
        outputs_digest=str(ctx.get("outputs_digest") or ""),
    )
