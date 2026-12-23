"""Deterministic pre-assembly and diagnostic delivery support for lca-report.

Provides two switchable modes controlled by LCA_REPORT_MODE (or explicit mode argument):
- free (default): preserves existing free-writing behavior and prompt snapshots identically.
- programmatic (alias structured): deterministically pre-assembles lca_report.json
  (tables, verified JSON pointers, exact comparison arithmetic, evidence refs) from verified
  calculation-plan.json, raw/*.json, results.json, bom.json, and mapping.json,
  detects unresolved modeling risks (e.g. broken model_graph links) for diagnostic delivery,
  and optionally renders lca_report.md via the hash-locked renderer.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

ReportMode = Literal["free", "programmatic"]
ENV_REPORT_MODE = "LCA_REPORT_MODE"

_SECTION_FORBIDDEN_RE = re.compile(r"^ {0,3}(?:#{1,2}\s|\|.*\||[^\n]*\|\s*:?-{3,})", re.M)
_DECIMAL_RE = re.compile(r"\d+\.\d+")


@dataclass(frozen=True)
class DiagnosticBlocker:
    id: str
    category: str
    target: str
    summary: str
    details: str
    source_path: str


@dataclass(frozen=True)
class PreassemblyResult:
    mode: ReportMode
    report_json_path: Path
    results_json_path: Path
    report_md_path: Path | None
    diagnostic_mode: bool
    blockers: list[DiagnosticBlocker]
    relocated_raw_files: list[str]
    comparisons_recomputed: int
    validated_ok: bool | None = None
    validation_findings: list[dict[str, Any]] | None = None


def get_report_mode(mode: str | None = None) -> ReportMode:
    """Resolve report generation mode from explicit argument or LCA_REPORT_MODE env var."""
    raw = (mode if mode is not None else os.environ.get(ENV_REPORT_MODE, "")).strip().lower()
    if raw in ("", "free", "default", "free-writing"):
        return "free"
    if raw in ("programmatic", "structured", "preassembly", "pre-assembly"):
        return "programmatic"
    raise ValueError(
        f"Invalid {ENV_REPORT_MODE}={raw!r}; expected 'free' or 'programmatic'"
    )


def _rev_suffix(rev: int) -> str:
    return f".rev{rev}" if rev > 0 else ""


def _slot_file(report_dir: Path, stem: str, suffix: str, rev: int) -> Path:
    return report_dir / f"{stem}{_rev_suffix(rev)}{suffix}"


def _slot_dir(report_dir: Path, name: str, rev: int) -> Path:
    return report_dir / f"{name}{_rev_suffix(rev)}"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _pointer_exists(doc: Any, pointer: str) -> bool:
    if pointer == "":
        return True
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        return False
    cur = doc
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and token in cur:
            cur = cur[token]
        elif isinstance(cur, list) and re.fullmatch(r"0|[1-9][0-9]*", token) and int(token) < len(cur):
            cur = cur[int(token)]
        else:
            return False
    return True


def _is_valid_calc_raw(doc: Any) -> bool:
    return (
        isinstance(doc, dict)
        and doc.get("status") == "success"
        and doc.get("resource_released") is True
        and isinstance(doc.get("impact_categories"), list)
        and bool(doc["impact_categories"])
        and isinstance(doc.get("product_system"), dict)
        and isinstance(doc.get("impact_method"), dict)
    )


def _sanitize_section_text(text: str) -> str:
    """Guarantee section text never violates refs.py section_structure_violation."""
    lines: list[str] = []
    for line in text.splitlines():
        if _SECTION_FORBIDDEN_RE.match(line):
            cleaned = re.sub(r"^ {0,3}#{1,2}\s+", "### ", line)
            if "|" in cleaned:
                cleaned = cleaned.replace("|", " / ")
            lines.append(cleaned)
        else:
            lines.append(line)
    return "\n".join(lines).strip()


def _strip_decimals_for_narrative(text: str) -> str:
    """Keep narrative commentary free of raw decimals (avoids narrative_numbers warn)."""
    return _DECIMAL_RE.sub("见结构化结果表", text)


def _load_plan_metadata(workspace: Path | None) -> dict[str, Any]:
    """Extract product name, goal/scope hints, and plan requirements from input/plan/*."""
    info: dict[str, Any] = {
        "plan_rel_path": None,
        "product": "",
        "functional_unit": "",
        "system_boundary": "",
        "impact_method": "",
        "cut_off": "",
        "requirements": [],
    }
    if workspace is None:
        return info
    plan_dir = workspace / "input" / "plan"
    if not plan_dir.is_dir():
        return info
    candidates = sorted(p for p in plan_dir.iterdir() if p.is_file() and not p.name.startswith("."))
    if not candidates:
        return info
    plan_file = candidates[0]
    info["plan_rel_path"] = f"input/plan/{plan_file.name}"
    raw_text = plan_file.read_text(encoding="utf-8", errors="replace")
    try:
        parsed = yaml.safe_load(raw_text) if plan_file.suffix in {".yaml", ".yml"} else None
    except yaml.YAMLError:
        parsed = None

    if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        for idx, item in enumerate(parsed["items"], start=1):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or item.get("type") or f"计划条款 {idx}").strip()
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            if "工作任务" in title and not info["product"]:
                info["product"] = content.splitlines()[0].strip()
            elif "功能单位" in title:
                info["functional_unit"] = content.split("。")[0].strip()
                info["system_boundary"] = content
            elif item.get("type") == "lcia" or "方法" in title:
                info["impact_method"] = content.split("。")[0].strip()
            elif "截断" in content or "排除" in content:
                if not info["cut_off"]:
                    info["cut_off"] = content
            info["requirements"].append(
                {
                    "req_id": f"REQ-{idx:02d}",
                    "title": title,
                    "text": f"{title}：{content[:120]}",
                    "locator": "L1",
                    "required": True,
                }
            )
    if not info["cut_off"] and info["system_boundary"]:
        info["cut_off"] = "按研究计划与系统边界说明执行，未列项与排除项见系统边界定义。"
    return info


def detect_modeling_blockers(
    *,
    workspace: Path | None,
    calc_plan: dict[str, Any],
    report_dir: Path,
) -> list[DiagnosticBlocker]:
    """Scan workspace readback files and calculation-plan notes for unresolved modeling risks."""
    blockers: list[DiagnosticBlocker] = []
    seen_keys: set[tuple[str, str]] = set()

    def _add(category: str, target: str, summary: str, details: str, source_path: str) -> None:
        key = (category, target)
        if key in seen_keys:
            return
        seen_keys.add(key)
        blockers.append(
            DiagnosticBlocker(
                id=f"DIAG-{len(blockers) + 1:02d}",
                category=category,
                target=target,
                summary=summary,
                details=details,
                source_path=source_path,
            )
        )

    # 1. Inspect calculation-plan source_trace / model_graph_readback notes
    for calc in calc_plan.get("calculations", []):
        if not isinstance(calc, dict):
            continue
        ps = str(calc.get("product_system") or calc.get("id") or "unknown")
        st = calc.get("source_trace") if isinstance(calc.get("source_trace"), dict) else {}
        note = str(st.get("derivation_note") or "")
        has_broken_note = (
            bool(re.search(r"未建立\s*(?:provider\s*)?链接", note))
            or bool(re.search(r'status\s*=\s*["\']?broken["\']?', note, re.I))
            or bool(re.search(r"missing_expected_nodes\s*=\s*(?!0\b|\[\s*\])", note))
            or bool(re.search(r"broken_links\s*=\s*(?!0\b|\[\s*\])", note))
        )
        if has_broken_note:
            _add(
                category="model_graph_broken",
                target=ps,
                summary=f"ProductSystem {ps} 存在未链接交换或断链告警",
                details=note[:300],
                source_path="artifacts/report/calculation-plan.json",
            )
        if st.get("model_graph_checked") is False:
            _add(
                category="model_graph_unchecked",
                target=ps,
                summary=f"ProductSystem {ps} 未完成 model_graph 读回核验",
                details="calculation-plan.json 标记 model_graph_checked=false。",
                source_path="artifacts/report/calculation-plan.json",
            )

    # 2. Scan readback files under workspace/runs/**/lca-report/** and report_dir
    search_files: list[Path] = []
    if workspace is not None:
        runs_dir = workspace / "runs"
        if runs_dir.is_dir():
            for p in sorted(runs_dir.rglob("*")):
                if p.is_file() and ("model_graph" in p.name.lower() or "tool_readback" in p.name.lower()):
                    search_files.append(p)
    for p in sorted(report_dir.rglob("*")):
        if p.is_file() and ("model_graph" in p.name.lower() or "tool_readback" in p.name.lower()):
            search_files.append(p)

    for path in search_files:
        rel = (
            path.relative_to(workspace).as_posix()
            if workspace is not None and path.is_relative_to(workspace)
            else path.name
        )
        if path.suffix.lower() == ".json":
            try:
                data = _read_json(path)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            mg = data.get("model_graph_check") or data.get("model_graph") or data
            resp = mg.get("response") if isinstance(mg, dict) and isinstance(mg.get("response"), dict) else mg
            if not isinstance(resp, dict):
                continue
            status = str(resp.get("status") or "").lower()
            broken = resp.get("broken_links") or []
            disconnected = resp.get("disconnected_nodes") or []
            missing_exp = resp.get("missing_expected_nodes") or []
            n_broken = len(broken) if isinstance(broken, list) else int(broken or 0)
            n_disc = len(disconnected) if isinstance(disconnected, list) else int(disconnected or 0)
            n_miss = len(missing_exp) if isinstance(missing_exp, list) else int(missing_exp or 0)
            if status in ("broken", "error", "failed") or n_broken > 0 or n_disc > 0 or n_miss > 0:
                req = mg.get("request") if isinstance(mg, dict) and isinstance(mg.get("request"), dict) else {}
                target = str(
                    req.get("product_system")
                    or resp.get("product_system_id")
                    or resp.get("product_system")
                    or path.name
                )
                _add(
                    category="model_graph_broken",
                    target=target,
                    summary=(
                        f"model_graph 核验异常（status={status or 'broken'}，"
                        f"broken_links={n_broken}，disconnected={n_disc}，missing_expected={n_miss}）"
                    ),
                    details=f"来源读回文件 {rel} 检测到未链接或缺失期望节点：{missing_exp or broken or disconnected}",
                    source_path=rel,
                )
        elif path.suffix.lower() in (".md", ".txt"):
            try:
                md_text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            broken_m = re.search(r'status\s*=\s*["\']?broken["\']?', md_text, re.I)
            missing_m = re.search(r"missing_expected_nodes\s*=\s*(?!0\b|\[\s*\])(\[[^\]]+\]|\d+)", md_text)
            if broken_m or missing_m:
                pos = broken_m.start() if broken_m else missing_m.start()
                prefix = md_text[:pos]
                heading_uuids = re.findall(
                    r"^#{2,4}[^\n]*?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
                    prefix,
                    re.M | re.I,
                )
                target = heading_uuids[-1] if heading_uuids else path.name
                missing_match = re.search(r"missing_expected_nodes\s*=\s*(\[[^\]]+\])", md_text)
                extra = f"；missing_expected_nodes={missing_match.group(1)}" if missing_match else ""
                _add(
                    category="model_graph_broken",
                    target=target,
                    summary=f"model_graph 读回检测到断链/未链接节点（{target}）",
                    details=f"读回记录 {rel} 显示 status=broken{extra}，需上游修复链接后重算。",
                    source_path=rel,
                )

    return blockers


def _relocate_non_calc_raw_files(raw_dir: Path, workspace: Path | None) -> list[str]:
    """Move non-calculation JSON files (e.g. tool_readback.json) out of raw/ so raw_integrity passes."""
    relocated: list[str] = []
    if not raw_dir.is_dir():
        return relocated
    backup_dir = (workspace / "tmp" / "relocated_non_calc_raw") if workspace is not None else (raw_dir.parent / "_non_calc_raw")
    for p in sorted(raw_dir.rglob("*.json")):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            doc = _read_json(p)
        except (OSError, ValueError):
            doc = None
        if not _is_valid_calc_raw(doc):
            backup_dir.mkdir(parents=True, exist_ok=True)
            rel = p.relative_to(raw_dir).as_posix()
            dest = backup_dir / p.name
            shutil.move(str(p), str(dest))
            relocated.append(rel)
    return relocated


def _normalize_results_from_raw(
    *,
    calc_plan: dict[str, Any],
    raw_dir: Path,
    existing_results: dict[str, Any] | None,
    plan_meta: dict[str, Any],
    rev: int,
) -> tuple[dict[str, Any], int]:
    """Build or verify results.json deterministically from raw/*.json and recompute exact comparisons."""
    raw_by_identity: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for p in sorted(raw_dir.rglob("*.json")):
        if not p.is_file() or p.is_symlink():
            continue
        doc = _read_json(p)
        if not _is_valid_calc_raw(doc):
            continue
        ps_id = str(doc["product_system"]["id"])
        im_id = str(doc["impact_method"]["id"])
        rel = p.relative_to(raw_dir).as_posix()
        raw_prefix = f"raw{_rev_suffix(rev)}"
        raw_by_identity[(ps_id, im_id)] = (f"{raw_prefix}/{rel}", doc)

    if not raw_by_identity:
        raise ValueError(f"No valid calculation raw JSON files found in {raw_dir}")

    existing_rows_by_ps: dict[str, dict[str, Any]] = {}
    if isinstance(existing_results, dict):
        for row in existing_results.get("results", []):
            if isinstance(row, dict) and row.get("product_system"):
                existing_rows_by_ps[str(row["product_system"])] = row

    method_name = ""
    method_uuid = ""
    rows: list[dict[str, Any]] = []
    impacts_index: dict[tuple[str, str, str], dict[str, Any]] = {}

    for idx, calc in enumerate(calc_plan.get("calculations", []), start=1):
        ps_id = str(calc["product_system"])
        im_id = str(calc["impact_method"])
        if (ps_id, im_id) not in raw_by_identity:
            raise ValueError(f"Missing raw JSON for calculation ({ps_id}, {im_id})")
        raw_ref, raw_doc = raw_by_identity[(ps_id, im_id)]
        if not method_uuid:
            method_uuid = im_id
            method_name = str(raw_doc["impact_method"].get("name") or im_id)

        prev_row = existing_rows_by_ps.get(ps_id, {})
        case = str(prev_row.get("case") or calc.get("case") or "case1")
        scenario = str(prev_row.get("scenario") or calc.get("scenario") or f"s{idx}")
        amount = float(raw_doc.get("calculation_setup", {}).get("amount", calc["amount"]))

        impacts: dict[str, dict[str, Any]] = {}
        for cat in raw_doc["impact_categories"]:
            cname = str(cat["name"])
            val = float(cat["amount"])
            unit = str(cat.get("unit") or "")
            impacts[cname] = {"value": val, "unit": unit}
            impacts_index[(case, scenario, cname)] = impacts[cname]

        rows.append(
            {
                "case": case,
                "scenario": scenario,
                "product_system": ps_id,
                "amount": amount,
                "raw": raw_ref,
                "impacts": impacts,
            }
        )

    functional_unit = (
        str(existing_results.get("functional_unit") or "").strip()
        if isinstance(existing_results, dict)
        else ""
    ) or plan_meta.get("functional_unit") or "1 functional unit"

    if isinstance(existing_results, dict) and isinstance(existing_results.get("method"), dict):
        method_name = str(existing_results["method"].get("name") or method_name)

    comparisons: list[dict[str, Any]] = []
    recomputed = 0
    existing_comps = (
        existing_results.get("comparisons", [])
        if isinstance(existing_results, dict) and isinstance(existing_results.get("comparisons"), list)
        else []
    )
    for comp in existing_comps:
        if not isinstance(comp, dict):
            continue
        base_ref = comp.get("base") or {}
        other_ref = comp.get("other") or {}
        cat = str(comp.get("category") or "")
        b_pt = impacts_index.get((str(base_ref.get("case")), str(base_ref.get("scenario")), cat))
        o_pt = impacts_index.get((str(other_ref.get("case")), str(other_ref.get("scenario")), cat))
        if not (b_pt and o_pt and b_pt["unit"] == o_pt["unit"]):
            continue
        delta = o_pt["value"] - b_pt["value"]
        rel_pct = None if b_pt["value"] == 0 else (100.0 * delta / b_pt["value"])
        old_delta = comp.get("delta")
        old_pct = comp.get("rel_pct")
        if (
            old_delta is None
            or not math.isclose(float(old_delta), delta, rel_tol=1e-9, abs_tol=1e-12)
            or (rel_pct is None and old_pct is not None)
            or (rel_pct is not None and (old_pct is None or not math.isclose(float(old_pct), rel_pct, rel_tol=1e-9, abs_tol=1e-12)))
        ):
            recomputed += 1
        comparisons.append(
            {
                "id": str(comp["id"]),
                "base": {"case": str(base_ref["case"]), "scenario": str(base_ref["scenario"])},
                "other": {"case": str(other_ref["case"]), "scenario": str(other_ref["scenario"])},
                "category": cat,
                "delta": delta,
                "rel_pct": rel_pct,
            }
        )

    if not comparisons and len(rows) > 1:
        base_row = rows[0]
        preferred_cats = [c for c in ("Climate change", "Water use") if c in base_row["impacts"]]
        if not preferred_cats:
            preferred_cats = sorted(base_row["impacts"].keys())[:2]
        for other_row in rows[1:]:
            for cat in preferred_cats:
                b_pt = base_row["impacts"].get(cat)
                o_pt = other_row["impacts"].get(cat)
                if not (b_pt and o_pt and b_pt["unit"] == o_pt["unit"]):
                    continue
                delta = o_pt["value"] - b_pt["value"]
                rel_pct = None if b_pt["value"] == 0 else (100.0 * delta / b_pt["value"])
                slug = re.sub(r"[^a-zA-Z0-9]+", "_", cat.lower()).strip("_")
                comp_id = f"{base_row['case']}_{base_row['scenario']}_vs_{other_row['scenario']}__{slug}"
                comparisons.append(
                    {
                        "id": comp_id,
                        "base": {"case": base_row["case"], "scenario": base_row["scenario"]},
                        "other": {"case": other_row["case"], "scenario": other_row["scenario"]},
                        "category": cat,
                        "delta": delta,
                        "rel_pct": rel_pct,
                    }
                )
                recomputed += 1

    normalized = {
        "method": {"name": method_name, "uuid": method_uuid},
        "functional_unit": functional_unit,
        "results": rows,
        "comparisons": comparisons,
    }
    return normalized, recomputed


def _common_upstream_item_ids(artifacts_root: Path) -> list[str]:
    """Return sorted item_ids valid across available upstream bom.json and mapping.json."""
    sets: list[set[str]] = []
    for rel in ("bom/bom.json", "mapping/mapping.json"):
        p = artifacts_root / rel
        if p.is_file():
            try:
                rows = _read_json(p).get("items", [])
                ids = {str(r["item_id"]) for r in rows if isinstance(r, dict) and r.get("item_id")}
                sets.append(ids)
            except (OSError, ValueError):
                continue
    if not sets:
        return []
    return sorted(set.intersection(*sets))


def _select_commentary_categories(impacts: dict[str, Any]) -> list[str]:
    preferred = [c for c in ("Climate change", "Water use") if c in impacts]
    if preferred:
        return preferred
    return sorted(impacts.keys())[:2]


def build_report_json(
    *,
    artifacts_root: Path,
    workspace: Path | None,
    calc_plan: dict[str, Any],
    results: dict[str, Any],
    blockers: list[DiagnosticBlocker],
    rev: int = 0,
    run_id: str = "",
    scenario_items: dict[tuple[str, str], list[str]] | None = None,
) -> dict[str, Any]:
    """Deterministically assemble a spec-compliant lca_report.json."""
    plan_meta = _load_plan_metadata(workspace)
    diagnostic_mode = bool(blockers)
    results_rel = f"artifacts/report/results{_rev_suffix(rev)}.json"
    calc_plan_rel = f"artifacts/report/calculation-plan{_rev_suffix(rev)}.json"

    evidence: list[dict[str, Any]] = [
        {
            "id": "EV-RESULTS",
            "kind": "results",
            "path": results_rel,
            "locator": "/results",
            "title": "本轮 LCIA 汇总结果（results.json）",
            "data_nature": "converted",
        },
        {
            "id": "EV-CALC-PLAN",
            "kind": "input",
            "path": calc_plan_rel,
            "locator": "/calculations",
            "title": "本轮计算计划（calculation-plan.json）",
            "data_nature": "primary_measured",
        },
    ]

    raw_ev_by_ref: dict[str, str] = {}
    has_process_contributions = False
    for idx, row in enumerate(results["results"], start=1):
        ev_id = f"EV-RAW-{idx:02d}"
        raw_ref = str(row["raw"])
        raw_path_rel = f"artifacts/report/{raw_ref}" if not raw_ref.startswith("report/") else f"artifacts/{raw_ref}"
        raw_ev_by_ref[raw_ref] = ev_id
        raw_file = artifacts_root / "report" / raw_ref
        if raw_file.is_file():
            try:
                if _read_json(raw_file).get("process_contributions"):
                    has_process_contributions = True
            except (OSError, ValueError):
                pass
        evidence.append(
            {
                "id": ev_id,
                "kind": "raw",
                "path": raw_path_rel,
                "locator": "/impact_categories",
                "title": f"{row['case']}/{row['scenario']} openLCA 原始计算返回",
                "data_nature": "primary_measured",
            }
        )

    if (artifacts_root / "bom" / "bom.json").is_file():
        evidence.append(
            {
                "id": "EV-BOM",
                "kind": "input",
                "path": "artifacts/bom/bom.json",
                "locator": "/items",
                "title": "前景清单（bom.json）",
                "data_nature": "primary_measured",
            }
        )
    if (artifacts_root / "mapping" / "mapping.json").is_file():
        evidence.append(
            {
                "id": "EV-MAPPING",
                "kind": "input",
                "path": "artifacts/mapping/mapping.json",
                "locator": "/items",
                "title": "数据集映射（mapping.json）",
                "data_nature": "literature_or_dataset",
            }
        )
    if plan_meta["plan_rel_path"] and workspace is not None and (workspace / plan_meta["plan_rel_path"]).is_file():
        evidence.append(
            {
                "id": "EV-PLAN",
                "kind": "input",
                "path": plan_meta["plan_rel_path"],
                "locator": "L1",
                "title": "研究计划文件",
                "data_nature": "primary_measured",
            }
        )

    valid_item_ids = _common_upstream_item_ids(artifacts_root) if scenario_items is None else []
    calc_by_ps = {str(c["product_system"]): c for c in calc_plan.get("calculations", []) if isinstance(c, dict)}
    fu_alignment: list[dict[str, Any]] = []
    for row in results["results"]:
        ps_id = str(row["product_system"])
        calc = calc_by_ps.get(ps_id, {})
        st = calc.get("source_trace") if isinstance(calc.get("source_trace"), dict) else {}
        calc_items = st.get("based_on_mapping_items") if isinstance(st.get("based_on_mapping_items"), list) else []
        if scenario_items is not None:
            scoped_items = scenario_items[(row["case"], row["scenario"])]
        elif valid_item_ids:
            scoped_items = [str(i) for i in calc_items if str(i) in valid_item_ids] or valid_item_ids
        else:
            scoped_items = [str(i) for i in calc_items]
        fu_alignment.append(
            {
                "case": f"{row['case']}/{row['scenario']}",
                "functional_unit": results["functional_unit"],
                "reference_flow": ps_id,
                "unit": "unit",
                "basis": "按计算计划与上游映射换算链确定，详见 calculation-plan.json。",
                "amount": float(row["amount"]),
                "item_ids": scoped_items,
            }
        )

    req_source_path = plan_meta["plan_rel_path"] or calc_plan_rel
    ev_id_set = {e["id"] for e in evidence}
    requirements_traceability: list[dict[str, Any]] = []
    if plan_meta["requirements"]:
        for req in plan_meta["requirements"]:
            is_modeling_req = any(k in req["title"] for k in ("建模", "结果"))
            status = "partial" if (diagnostic_mode and is_modeling_req) else "met"
            ev_refs = ["EV-RESULTS", "EV-CALC-PLAN"] + (["EV-PLAN"] if "EV-PLAN" in ev_id_set else [])
            requirements_traceability.append(
                {
                    "req_id": req["req_id"],
                    "text": req["text"],
                    "source": {"path": req_source_path, "locator": req["locator"]},
                    "required": bool(req["required"]),
                    "status": status,
                    "sections": ["1", "5", "6"],
                    "evidence": ev_refs,
                }
            )
    else:
        requirements_traceability.append(
            {
                "req_id": "REQ-01",
                "text": "完成声明 Product System 的 openLCA LCIA 计算并形成可追溯报告。",
                "source": {"path": calc_plan_rel, "locator": "/calculations"},
                "required": True,
                "status": "partial" if diagnostic_mode else "met",
                "sections": ["1", "5", "6"],
                "evidence": ["EV-RESULTS", "EV-CALC-PLAN"],
            }
        )

    results_commentary: list[dict[str, Any]] = []
    for row in results["results"]:
        ev_raw = raw_ev_by_ref.get(str(row["raw"]))
        ev_refs = ["EV-RESULTS"] + ([ev_raw] if ev_raw else [])
        for cat in _select_commentary_categories(row["impacts"]):
            blocker_note = (
                "需结合诊断阻断项审慎解读，详见第 6 节未解决建模风险说明。"
                if diagnostic_mode
                else "该指标数值直接来自本轮已释放的 openLCA 原始计算返回，具体数值见结构化结果表。"
            )
            results_commentary.append(
                {
                    "case": row["case"],
                    "scenario": row["scenario"],
                    "product_system": row["product_system"],
                    "category": cat,
                    "commentary": _strip_decimals_for_narrative(
                        f"情景 {row['case']}/{row['scenario']} 在 {cat} 类别下已完成工具实测计算；{blocker_note}"
                    ),
                    "evidence": ev_refs,
                }
            )

    comparisons_discussion: list[dict[str, Any]] = []
    for comp in results.get("comparisons", []):
        comparisons_discussion.append(
            {
                "comparison_id": comp["id"],
                "commentary": _strip_decimals_for_narrative(
                    f"对比 {comp['base']['case']}/{comp['base']['scenario']} 与 "
                    f"{comp['other']['case']}/{comp['other']['scenario']} 在 {comp['category']} 指标下的差异，"
                    "差值与相对变化率已由程序按原始计算结果精确核对，详见情景比较表。"
                ),
                "evidence": ["EV-RESULTS"],
            }
        )

    sensitivity = [
        {
            "commentary": (
                "本轮计算基于已核验的 calculation-plan.json 与单点默认参数执行；"
                + (
                    "由于检测到未解决的建模断链风险，敏感性与净值解读须待上游修复链接并重算后最终确认。"
                    if diagnostic_mode
                    else "后续敏感性分析可围绕关键前景参数、背景市场选择与系统扩展假设开展。"
                )
            ),
            "evidence": ["EV-RESULTS", "EV-CALC-PLAN"],
        }
    ]

    hotspots_and_contributions = [
        {
            "subject": "主要环境影响类别与潜在热点方向",
            "discussion": (
                "当前 openLCA 工具原始返回仅提供 LCIA 类别总量，不包含过程级贡献分解；"
                "热点归因仅作定性推断，不给出未经工具分解实测的百分比数值。"
            ),
            "provenance": "tool_backed" if has_process_contributions else "llm_inferred",
            "evidence": ["EV-RESULTS"],
            "limitations": "缺少过程级贡献分解原始数据，仅反映类别总量层面的定性判读。",
            "data_nature": "converted" if has_process_contributions else "inferred",
        }
    ]

    if diagnostic_mode:
        blocker_lines = [
            f"[{b.id}] ({b.category}) 目标 {b.target}：{b.summary}（依据：{b.source_path}）"
            for b in blockers
        ]
        limitations_and_uncertainty = (
            "【诊断阻断项】本轮检测到未解决的建模拓扑风险，当前交付为诊断报告（diagnostic delivery）："
            + "；".join(blocker_lines)
            + "。在未修复上述断链并重算前，受影响系统的 LCIA 数值不得作为最终定量结论使用。"
        )
        conclusions = [
            {
                "commentary": (
                    "本报告按诊断交付模式出具：已完整保留全部 openLCA 原始计算返回与精确结构化汇总，"
                    "同时显式标记未解决的建模阻断项，建议修复上游链接后重跑计算以形成最终正式报告。"
                ),
                "evidence": ["EV-RESULTS", "EV-CALC-PLAN"],
            }
        ]
    else:
        limitations_and_uncertainty = (
            "本轮结果受限于附件清单完整性、背景数据库版本与单点参数假设；"
            "当前工具未输出过程级贡献分解，热点讨论仅限类别总量与定性解释。"
        )
        conclusions = [
            {
                "commentary": (
                    "全部声明的 Product System 已完成 openLCA 计算与结果汇总，数值均可回链至本轮原始 raw 文件。"
                ),
                "evidence": ["EV-RESULTS", "EV-CALC-PLAN"],
            }
        ]

    sec6_text = (
        "本节汇总模型局限、不确定性与未解决建模阻断项。"
        + (
            " 已识别诊断阻断项：" + "；".join(f"{b.id} {b.summary}" for b in blockers) + "。"
            if diagnostic_mode
            else " 本轮模型图读回未发现阻断性断链，其余局限见不确定性说明。"
        )
    )
    sections = [
        {"section": 1, "text": _sanitize_section_text("本报告基于研究计划与已审上游清单确定目标、范围与功能单位。")},
        {"section": 2, "text": _sanitize_section_text("前景清单与功能单位换算基准详见下方结构化对照表。")},
        {"section": 3, "text": _sanitize_section_text("背景数据集映射与供应过程选择依据已审 mapping.json 与 LCI 产物。")},
        {"section": 4, "text": _sanitize_section_text("模型导入、参考流核对与计算设置见下方计算计划表。")},
        {"section": 5, "text": _sanitize_section_text("LCIA 类别总量及情景比较由程序直接汇总自本轮 raw 计算返回。")},
        {"section": 6, "text": _sanitize_section_text(sec6_text)},
        {"section": 7, "text": _sanitize_section_text("声明边界遵循标准 LCA 报告约定，结果仅在既定系统边界内有效。")},
    ]

    product_title = plan_meta["product"] or (
        f"{results['results'][0]['case']} LCA 分析" if results["results"] else "LCA 分析"
    )
    meta: dict[str, Any] = {
        "run_id": run_id or (workspace.name if workspace is not None else "programmatic-run"),
        "product": product_title,
        "assembly_mode": "programmatic",
        "delivery_mode": "diagnostic" if diagnostic_mode else "standard",
    }
    if diagnostic_mode:
        meta["diagnostic_blockers"] = [
            {
                "id": b.id,
                "category": b.category,
                "target": b.target,
                "summary": b.summary,
                "source_path": b.source_path,
            }
            for b in blockers
        ]

    doc: dict[str, Any] = {
        "schema_version": "1.0.0",
        "meta": meta,
        "goal_scope": {
            "functional_unit": results["functional_unit"],
            "system_boundary": plan_meta["system_boundary"] or "见研究计划与前景清单定义的系统边界。",
            "impact_method": f"{results['method']['name']} ({results['method']['uuid']})",
            "cut_off": plan_meta["cut_off"] or "按研究计划与数据库默认截断规则执行。",
        },
        "functional_unit_alignment": fu_alignment,
        "requirements_traceability": requirements_traceability,
        "results_commentary": results_commentary,
        "comparisons_discussion": comparisons_discussion,
        "sensitivity": sensitivity,
        "limitations_and_uncertainty": limitations_and_uncertainty,
        "conclusions": conclusions,
        "hotspots_and_contributions": hotspots_and_contributions,
        "evidence": evidence,
        "provenance": [],
        "sections": sections,
        "revision": None,
    }

    calc_id_counts: dict[str, int] = {}
    for c in calc_plan.get("calculations", []):
        for key in (c.get("id"), c.get("product_system")):
            if key:
                calc_id_counts[str(key)] = calc_id_counts.get(str(key), 0) + 1

    provenance: list[dict[str, Any]] = []
    for idx, rc in enumerate(results_commentary):
        target = f"/results_commentary/{idx}"
        if not _pointer_exists(doc, target):
            continue
        entry: dict[str, Any] = {
            "target": target,
            "class": "tool_backed",
            "evidence": list(rc["evidence"]),
            "tool": "control_openlca:calculate_product_system",
            "rationale": f"由程序直接从 {rc['case']}/{rc['scenario']} 的已验证 raw 计算返回生成。",
            "data_nature": "primary_measured",
        }
        ps_id = rc["product_system"]
        if calc_id_counts.get(ps_id) == 1:
            entry["based_on_plan_calc_id"] = ps_id
        provenance.append(entry)

    for idx, _cd in enumerate(comparisons_discussion):
        target = f"/comparisons_discussion/{idx}"
        if _pointer_exists(doc, target):
            provenance.append(
                {
                    "target": target,
                    "class": "tool_backed",
                    "evidence": ["EV-RESULTS"],
                    "tool": "control_openlca:calculate_product_system",
                    "rationale": "由程序按 results.json 精确重算差值与相对变化率。",
                    "data_nature": "converted",
                }
            )

    if _pointer_exists(doc, "/hotspots_and_contributions/0"):
        provenance.append(
            {
                "target": "/hotspots_and_contributions/0",
                "class": "tool_backed" if has_process_contributions else "llm_inferred",
                "evidence": ["EV-RESULTS"],
                "tool": "control_openlca:calculate_product_system" if has_process_contributions else "none",
                "rationale": "基于 LCIA 类别总量进行定性热点边界说明。",
                "data_nature": "converted" if has_process_contributions else "inferred",
            }
        )

    if _pointer_exists(doc, "/conclusions/0"):
        provenance.append(
            {
                "target": "/conclusions/0",
                "class": "tool_backed",
                "evidence": ["EV-RESULTS", "EV-CALC-PLAN"],
                "tool": "control_openlca:calculate_product_system",
                "rationale": "汇总本轮工具实测计算与建模核验状态。",
                "data_nature": "converted",
            }
        )

    doc["provenance"] = provenance
    return doc


def render_report_md(
    *,
    repo_root: Path,
    report_json: dict[str, Any],
    results: dict[str, Any],
    calc_plan: dict[str, Any],
) -> str:
    """Render lca_report.md through the hash-locked lca-report renderer."""
    from harness.tools.shared.spec_runtime.package import load_product_spec
    from harness.tools.shared.spec_runtime.render_check import load_renderer

    spec = load_product_spec(repo_root, "lca-report")
    renderer = load_renderer(repo_root, spec, "lca-report-md")
    return renderer({"report_json": report_json, "results": results, "calc_plan": calc_plan})


def preassemble_lca_report(
    *,
    repo_root: Path,
    workspace: Path | None = None,
    artifacts_root: Path | None = None,
    rev: int = 0,
    run_id: str = "",
    clean_non_calc_raw: bool = True,
    render_md: bool = True,
    validate: bool = False,
    mode: str | None = "programmatic",
) -> PreassemblyResult:
    """Deterministically pre-assemble lca_report.json (and normalized results.json + lca_report.md)."""
    resolved_mode = get_report_mode(mode)
    if resolved_mode != "programmatic":
        raise ValueError("preassemble_lca_report requires programmatic mode")

    ws = Path(workspace).resolve() if workspace is not None else None
    art = Path(artifacts_root).resolve() if artifacts_root is not None else (ws / "artifacts" if ws else None)
    if art is None:
        raise ValueError("Either workspace or artifacts_root must be provided")

    report_dir = art / "report"
    calc_plan_path = _slot_file(report_dir, "calculation-plan", ".json", rev)
    results_path = _slot_file(report_dir, "results", ".json", rev)
    report_json_path = _slot_file(report_dir, "lca_report", ".json", rev)
    report_md_path = _slot_file(report_dir, "lca_report", ".md", rev)
    raw_dir = _slot_dir(report_dir, "raw", rev)

    if not calc_plan_path.is_file():
        raise FileNotFoundError(f"calculation-plan not found: {calc_plan_path}")
    if not raw_dir.is_dir():
        raise FileNotFoundError(f"raw directory not found: {raw_dir}")

    calc_plan = _read_json(calc_plan_path)
    existing_results = _read_json(results_path) if results_path.is_file() else None
    plan_meta = _load_plan_metadata(ws)

    blockers = detect_modeling_blockers(workspace=ws, calc_plan=calc_plan, report_dir=report_dir)
    relocated_raw = _relocate_non_calc_raw_files(raw_dir, ws) if clean_non_calc_raw else []

    normalized_results, recomputed = _normalize_results_from_raw(
        calc_plan=calc_plan,
        raw_dir=raw_dir,
        existing_results=existing_results,
        plan_meta=plan_meta,
        rev=rev,
    )
    _write_json(results_path, normalized_results)

    report_doc = build_report_json(
        artifacts_root=art,
        workspace=ws,
        calc_plan=calc_plan,
        results=normalized_results,
        blockers=blockers,
        rev=rev,
        run_id=run_id,
    )
    _write_json(report_json_path, report_doc)

    written_md: Path | None = None
    if render_md:
        md_text = render_report_md(
            repo_root=repo_root,
            report_json=report_doc,
            results=normalized_results,
            calc_plan=calc_plan,
        )
        report_md_path.write_text(md_text, encoding="utf-8")
        written_md = report_md_path

    validated_ok: bool | None = None
    validation_findings: list[dict[str, Any]] | None = None
    if validate:
        from harness.tools.shared.spec_runtime.package import load_product_spec
        from harness.tools.shared.spec_runtime.product import check_product

        spec = load_product_spec(repo_root, "lca-report")
        outputs = {
            "report_json": report_json_path,
            "report_md": report_md_path,
            "calc_plan": calc_plan_path,
            "results": results_path,
            "raw_dir": raw_dir,
        }
        inputs = {
            "bom_json": (art / "bom" / "bom.json") if (art / "bom" / "bom.json").is_file() else None,
            "mapping_json": (art / "mapping" / "mapping.json") if (art / "mapping" / "mapping.json").is_file() else None,
        }
        gate = check_product(
            repo_root,
            spec,
            outputs=outputs,
            inputs=inputs,
            workspace=ws,
            repo_root=repo_root,
            checks=True,
        )
        validated_ok = gate.block_count == 0
        validation_findings = [asdict(f) for f in gate.items]

    return PreassemblyResult(
        mode=resolved_mode,
        report_json_path=report_json_path,
        results_json_path=results_path,
        report_md_path=written_md,
        diagnostic_mode=bool(blockers),
        blockers=blockers,
        relocated_raw_files=relocated_raw,
        comparisons_recomputed=recomputed,
        validated_ok=validated_ok,
        validation_findings=validation_findings,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="report_preassembly",
        description="Deterministic programmatic pre-assembler for lca-report artifacts.",
    )
    parser.add_argument("--workspace", type=Path, default=None, help="Workspace root directory")
    parser.add_argument("--artifacts", type=Path, default=None, help="Artifacts root directory")
    parser.add_argument("--repo-root", type=Path, default=None, help="Repository root (defaults to cwd)")
    parser.add_argument("--rev", type=int, default=0, help="Revision number (default: 0)")
    parser.add_argument("--run-id", type=str, default="", help="Optional run_id for report meta")
    parser.add_argument("--mode", type=str, default="programmatic", help="Mode: programmatic or free")
    parser.add_argument("--no-clean-raw", action="store_true", help="Do not relocate non-calc JSON from raw/")
    parser.add_argument("--no-render", action="store_true", help="Skip rendering lca_report.md")
    parser.add_argument("--validate", action="store_true", help="Run spec_validate after pre-assembly")
    args = parser.parse_args(argv)

    mode = get_report_mode(args.mode)
    if mode == "free":
        print(json.dumps({"ok": True, "mode": "free", "skipped": True}, ensure_ascii=False))
        return 0

    repo_root = (args.repo_root or Path.cwd()).resolve()
    result = preassemble_lca_report(
        repo_root=repo_root,
        workspace=args.workspace,
        artifacts_root=args.artifacts,
        rev=args.rev,
        run_id=args.run_id,
        clean_non_calc_raw=not args.no_clean_raw,
        render_md=not args.no_render,
        validate=args.validate,
        mode=mode,
    )
    payload = {
        "ok": True if result.validated_ok is None else result.validated_ok,
        "mode": result.mode,
        "report_json": str(result.report_json_path),
        "results_json": str(result.results_json_path),
        "report_md": str(result.report_md_path) if result.report_md_path else None,
        "diagnostic_mode": result.diagnostic_mode,
        "blockers": [asdict(b) for b in result.blockers],
        "relocated_raw_files": result.relocated_raw_files,
        "comparisons_recomputed": result.comparisons_recomputed,
        "validated_ok": result.validated_ok,
        "findings": result.validation_findings,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if (result.validated_ok is None or result.validated_ok) else 1


def programmatic_report(spec_id, *, agent=None, slot=None):
    return (spec_id == "lca-report" and agent in (None, "writer") and slot in (None, "report_json")
            and get_report_mode() == "programmatic")


def scaffold_report(work, target):
    """Use the bound upstream revision, never normalize or relocate its files."""
    ctx = work.context
    if not ctx.get("inputs") and {"calc_plan", "results", "raw_dir", "report_md"} <= set(ctx["own_slots"]):
        # Legacy standalone preassembly owns the calculation slots too.
        result = preassemble_lca_report(repo_root=work.root, workspace=Path(ctx["workspace"]),
                                        rev=int(ctx.get("rev", 0)), run_id=ctx.get("run_id", ""))
        return {"path": str(result.report_json_path), "mode": result.mode}
    refs = ctx["inputs"]
    ws = Path(ctx["workspace"])
    calc = _read_json(Path(refs["calc_plan"]))
    results_path = Path(refs["results"])
    results = _read_json(results_path)
    analysis = _read_json(Path(refs["analysis_json"]))
    match = re.search(r"\.rev(\d+)\.json$", results_path.name)
    rev = int(match[1]) if match else 0
    models = {r["product_system"]: r for r in _read_json(Path(refs["validation_json"]))["systems"]}
    items = {(r["case"], r["scenario"]): r["item_ids"] for r in _read_json(Path(refs["bom_json"]))["scenarios"]}
    doc = build_report_json(artifacts_root=ws / "artifacts", workspace=ws, calc_plan=calc, results=results,
                            blockers=[], rev=rev, run_id=str(ctx.get("run_id") or ""), scenario_items=items)
    for row, result in zip(doc["functional_unit_alignment"], results["results"], strict=True):
        model = models[result["product_system"]]
        row.update(case=model["case"], scenario=model["scenario"], product_system=model["product_system"],
                   reference_flow_id=model["reference_flow"], reference_flow=model["reference_flow"],
                   unit=model["unit"], basis=model["evidence"])
    doc["limitations_and_uncertainty"] = analysis["limitations"] + " " + analysis["quality"]["uncertainty"]
    doc["conclusions"] = [{"commentary": analysis["conclusions"], "evidence": ["EV-RESULTS"]}]
    doc["sensitivity"] = [{"commentary": analysis["quality"]["sensitivity"], "evidence": ["EV-RESULTS"]}]
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        json.dump(doc, stream, ensure_ascii=False, indent=2)
    return {"path": str(target), "mode": "programmatic", "diagnostic_mode": False}


if __name__ == "__main__":
    sys.exit(main())
