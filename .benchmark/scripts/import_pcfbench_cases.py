#!/usr/bin/env python3
"""把 PCFBench jsonl（cache 或本地副本）转化成案例树。

默认写出到 ``.benchmark/imported/<大类>/<子类>/<case_id>/``（整树 gitignore，仅 README 进仓）。

官方给法（与 PCFBench 一致）：
- **extract**：plan/``query.md`` = ``input.query`` 题面-only；知识 = ``document_text`` → ``input/reference.md``；
  ``source_url`` 只写 ``meta.yaml``（非 agent 附件）。``--source-pdfs`` 可选落 ``.cache`` 供核对，非评测输入。
- **T1/T2/T3**：plan = 官方英文 user prompt 题面-only；附件仅 ``pcfbench_input.json``（官方 ``input``）。
- **T2/T3（01 singleshot）**：题面不含内联 picklist；全量 ``ecoinvent_picklist.jsonl`` 由 run_batch 以 knowledge 挂载。
- **T3 金标**：``expected.options`` → ``truth/mapping.json``（+ 可选 ``truth/pcfbench_expected.json`` 审计）；**禁止** ``input/options.json``（防 agent 泄漏）。

跑批：extract 挂 ``reference.md`` ``type=knowledge``；T1/T2/T3 挂 ``pcfbench_input.json`` ``type=bom``（mapping 不挂金标）。

也可 ``--out-root .cache/benchmark/cases``。最小可用：task4/5→extract；task1→decomposition；task3→mapping；task2→triage。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import random
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CACHE = REPO / ".cache" / "benchmark"
DEFAULT_OUT = REPO / ".benchmark" / "imported"
# 本地旁路：.eval/data/pcfbench（.eval/* 已 ignore）
FALLBACK_DATA = REPO / ".eval" / "data" / "pcfbench"

ECOINVENT_PICKLIST_REL = Path(".benchmark/lci/pcfbench_official/ecoinvent_picklist.jsonl")
PICKLIST_KNOWLEDGE_FILENAME = "ecoinvent_picklist.jsonl"

_KNOWLEDGE_PICKLIST_TRIAGE = (
    f"\n\nThe full ecoinvent activity picklist is attached as knowledge file "
    f"`{PICKLIST_KNOWLEDGE_FILENAME}` (JSONL; fields include reference_product_name). "
    "Read or search that file as needed. Any ecoinvent activity you cite must be an "
    "exact reference_product_name from that picklist."
)
_KNOWLEDGE_PICKLIST_MAPPING = (
    f"\n\nThe full ecoinvent reference product picklist is attached as knowledge file "
    f"`{PICKLIST_KNOWLEDGE_FILENAME}` (JSONL). "
    "Select the best matching product; your answer must use an exact "
    "reference_product_name from that file."
)


def load_ecoinvent_picklist_names(repo: Path | None = None) -> list[str]:
    """Load reference_product_name values from vendored picklist (file order, no filter)."""
    root = repo or REPO
    path = root / ECOINVENT_PICKLIST_REL
    if not path.is_file():
        raise FileNotFoundError(f"Missing ecoinvent picklist: {path}")
    names: list[str] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in picklist {path}:{line_no}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"Expected JSON object in picklist {path}:{line_no}")
        if "reference_product_name" not in obj:
            raise ValueError(
                f"Missing reference_product_name in picklist {path}:{line_no}"
            )
        names.append(str(obj["reference_product_name"]))
    if not names:
        raise ValueError(f"Empty ecoinvent picklist: {path}")
    return names


TASK_MAP: dict[str, dict[str, str]] = {
    "task1": {
        "filename": "task1_decomposition.jsonl",
        "category": "bom",
        "subcategory": "decomposition",
        "pcfbench_task": "task1_decomposition",
        "kind": "decomposition",
    },
    "task4": {
        "filename": "task4_extraction_material.jsonl",
        "category": "bom",
        "subcategory": "extract",
        "pcfbench_task": "task4_extraction_material",
        "kind": "extract",
    },
    "task5": {
        "filename": "task5_extraction_energy.jsonl",
        "category": "bom",
        "subcategory": "extract",
        "pcfbench_task": "task5_extraction_energy",
        "kind": "extract",
    },
    "task3": {
        "filename": "task3_mapping.jsonl",
        "category": "lci",
        "subcategory": "mapping",
        "pcfbench_task": "task3_mapping",
        "kind": "mapping",
    },
    "task2": {
        "filename": "task2_triage.jsonl",
        "category": "lci",
        "subcategory": "triage",
        "pcfbench_task": "task2_triage",
        "kind": "triage",
    },
}

# PCFBench 原文单位 → claim_f1 认识的单位（未知则原样保留）
UNIT_ALIASES: dict[str, str] = {
    "grams": "g",
    "gram": "g",
    "kilograms": "kg",
    "kilogram": "kg",
    "lbs": "lbs",  # scorer 未归一；保留原文供人工
    "percent": "percent",
    "%": "%",
    "wt%": "wt%",
    "mass%": "mass%",
}



def url_sha256(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


def cached_source_pdf(cache_root: Path, source_url: str) -> Path | None:
    """Locate PDF downloaded by ``download_pcfbench.py --source-pdfs``."""
    url = (source_url or "").strip()
    if not url:
        return None
    pdf = cache_root / "pcfbench" / "source_pdfs" / "by_url" / f"{url_sha256(url)}.pdf"
    if pdf.is_file() and pdf.stat().st_size > 0:
        return pdf
    return None


def link_or_copy(src: Path, dest: Path) -> str:
    """Prefer hardlink, then symlink, then copy. Returns method used."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() or dest.is_symlink():
        dest.unlink()
    try:
        os.link(src, dest)
        return "hardlink"
    except OSError:
        pass
    try:
        dest.symlink_to(src.resolve())
        return "symlink"
    except OSError:
        pass
    shutil.copy2(src, dest)
    return "copy"



def write_raw_input_json(case_dir: Path, inp: dict[str, Any]) -> None:
    """Hang PCFBench original input object (no md conversion)."""
    (case_dir / "input" / "pcfbench_input.json").write_text(
        json.dumps(inp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def pcfbench_triage_user_prompt(
    inp: dict[str, Any], *, picklist_names: list[str] | None = None
) -> str:
    """Official PCFBench triage user prompt (market + root context; optional picklist)."""
    market = inp.get("market") or {}
    ctx = inp.get("material_context_data") or {}
    market_name = str(market.get("name") or "")
    market_desc = str(market.get("description") or "")
    material_name = str(ctx.get("material_name") or "")
    ctx_name = ctx.get("name")
    ctx_desc = ctx.get("description")
    body = (
        "MARKET (this is the thing to triage):\n"
        f"  name: {market_name}\n"
        f"  description: {market_desc}\n"
        "\n"
        "ROOT MATERIAL CONTEXT (the original material whose BOM expansion "
        "contains the market above; DO NOT triage this):\n"
        f"  material_name: {material_name}\n"
        f"  name: {ctx_name if ctx_name not in (None, '') else 'Not provided'}\n"
        f"  description: {ctx_desc if ctx_desc not in (None, '') else 'Not provided'}\n"
    )
    if picklist_names is not None:
        body += "\n\nEcoinvent activities:\n" + "\n".join(picklist_names)
    else:
        body += _KNOWLEDGE_PICKLIST_TRIAGE
    return body


def pcfbench_mapping_user_prompt(
    inp: dict[str, Any], *, options: list[Any] | None
) -> str:
    """Official PCFBench mapping user prompt; options = provided closed list."""
    material = str(inp.get("material_name") or "")
    prompt = f"Material: {material}"
    description = inp.get("description")
    if description:
        prompt += f"\nDescription: {description}"
    supplier = inp.get("supplier")
    if supplier:
        prompt += f"\nSupplier: {supplier}"
    purchaser = inp.get("purchaser_context")
    if purchaser not in (None, "", {}):
        prompt += f"\nPurchaser context: {json.dumps(purchaser, ensure_ascii=False)}"
    if options is not None:
        products_str = "\n".join(str(x) for x in options)
        prompt += (
            f"\n\nEcoinvent reference products:\n{products_str}"
            f"\n\nSelect the best matching product."
        )
    else:
        prompt += _KNOWLEDGE_PICKLIST_MAPPING
    return prompt + "\n"


def pcfbench_decomposition_user_prompt(inp: dict[str, Any]) -> str:
    """Official PCFBench decomposition user prompt."""
    product = str(inp.get("product_name") or "")
    description = str(inp.get("description") or "")
    unit = str(inp.get("quantity_unit") or "")
    return (
        f"Product: {product}\n"
        f"Description: {description}\n"
        f"Functional unit: {unit}\n\n"
        f"List the BOM components.\n"
    )


def slug_case_id(prefix: str, upstream_id: str) -> str:
    raw = re.sub(r"[^a-zA-Z0-9]+", "-", upstream_id.strip()).strip("-").lower()
    if not raw:
        raw = "unknown"
    if len(raw) > 48:
        raw = raw[:48].rstrip("-")
    return f"{prefix}-{raw}"


def resolve_jsonl(task_key: str, cache_root: Path, source: Path | None) -> Path:
    filename = TASK_MAP[task_key]["filename"]
    if source is not None:
        path = source if source.is_file() else source / filename
        if not path.is_file():
            raise SystemExit(f"找不到源文件：{path}")
        return path
    candidates = [cache_root / "pcfbench" / "unverified" / filename]
    pcf_root = cache_root / "pcfbench"
    if pcf_root.is_dir():
        candidates.extend(sorted(pcf_root.glob(f"*/{filename}")))
    candidates.append(FALLBACK_DATA / filename)
    # de-dupe while preserving order
    seen: set[Path] = set()
    ordered: list[Path] = []
    for c in candidates:
        r = c.resolve() if c.exists() else c
        if r in seen:
            continue
        seen.add(r)
        ordered.append(c)
    for c in ordered:
        if c.is_file():
            return c
    raise SystemExit(
        f"找不到 {filename}。先：python3 .benchmark/scripts/download_pcfbench.py\n"
        f"或 --source 指向 jsonl / 其目录。试过：{[str(c) for c in ordered]}"
    )


def iter_rows(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def norm_unit(unit: Any) -> str | None:
    if unit is None:
        return None
    text = str(unit).strip()
    if not text:
        return None
    return UNIT_ALIASES.get(text.casefold(), text)


def claims_from_expected(expected: dict[str, Any]) -> dict[str, Any]:
    claims: list[dict[str, Any]] = []
    for i, c in enumerate(expected.get("claims") or []):
        evidence = c.get("evidence")
        if isinstance(evidence, list):
            evidence = " | ".join(str(x) for x in evidence)
        claims.append(
            {
                "claim_id": f"c{i + 1}",
                "item_id": f"c{i + 1}",
                "field": "quantity",
                "value": c.get("value"),
                "unit": norm_unit(c.get("unit")),
                "text": str(evidence or c.get("value") or ""),
                "evidence": evidence,
            }
        )
    return {"abstained": not bool(claims), "claims": claims}


def write_extract_case(
    out_dir: Path,
    *,
    case_id: str,
    row: dict[str, Any],
    task_meta: dict[str, str],
    dry_run: bool,
    cache_root: Path,
) -> dict[str, Any]:
    inp = row.get("input") or {}
    query = str(inp.get("query") or "").strip()
    source_url = str(inp.get("source_url") or "").strip()
    document_text = str(inp.get("document_text") or "")
    expected = row.get("expected_output") or {}
    # PDF cache 仅人工核对（可选）；不作 agent 知识、不进 input/
    pdf_src = cached_source_pdf(cache_root, source_url) if source_url else None
    meta = {
        "case_id": case_id,
        "pcfbench_task": task_meta["pcfbench_task"],
        "pcfbench_id": row.get("id"),
        "license_note": "PCFBench CC BY-NC-SA 4.0。由 import_pcfbench_cases.py 生成；默认在 imported/ 不进 git。",
        "tags": ["imported", "pcfbench", task_meta["pcfbench_task"]],
        "difficulty": "unrated",
        "source_url": source_url or None,
        "product_category": (row.get("metadata") or {}).get("product_category"),
        "knowledge": "input/reference.md",
    }
    if pdf_src is not None:
        meta["source_pdf_cache"] = str(pdf_src)
    meta = {k: v for k, v in meta.items() if v is not None}
    # 题面-only：只留 PCFBench 英文题；勿加 case_id 标题或来源脚注（source_url 在 meta.yaml）
    query_md = f"{query}\n" if query else "\n"
    truth = claims_from_expected(expected if isinstance(expected, dict) else {})
    has_doc = bool(document_text.strip())
    info: dict[str, Any] = {
        "case_id": case_id,
        "kind": "extract",
        "n_claims": len(truth["claims"]),
        "has_reference": has_doc,
        "source_url": source_url or None,
    }
    if not has_doc:
        info["knowledge_error"] = "missing_document_text"
    if dry_run:
        return info
    case_dir = out_dir / case_id
    (case_dir / "input").mkdir(parents=True, exist_ok=True)
    (case_dir / "truth").mkdir(parents=True, exist_ok=True)
    (case_dir / "eval" / "artifacts").mkdir(parents=True, exist_ok=True)
    (case_dir / "meta.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (case_dir / "input" / "query.md").write_text(query_md, encoding="utf-8")
    # 官方知识 = document_text 纯文本；清掉曾误挂的 reference.pdf
    legacy_pdf = case_dir / "input" / "reference.pdf"
    if legacy_pdf.exists() or legacy_pdf.is_symlink():
        legacy_pdf.unlink()
    if has_doc:
        (case_dir / "input" / "reference.md").write_text(document_text, encoding="utf-8")
    else:
        legacy_md = case_dir / "input" / "reference.md"
        if legacy_md.exists() or legacy_md.is_symlink():
            legacy_md.unlink()
    nl = chr(10)
    (case_dir / "truth" / "claims.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + nl, encoding="utf-8"
    )
    (case_dir / "eval" / "artifacts" / "claims.json").write_text(
        json.dumps({"abstained": True, "claims": []}, ensure_ascii=False, indent=2)
        + nl,
        encoding="utf-8",
    )
    (case_dir / "eval" / "events.jsonl").write_text("", encoding="utf-8")
    return info



def mapping_truth(expected: dict[str, Any], material_name: str) -> dict[str, Any]:
    options = list(expected.get("options") or [])
    banned = expected.get("banned_substring")
    if isinstance(banned, str):
        banned_list = [banned]
    elif isinstance(banned, list):
        banned_list = [str(x) for x in banned if x]
    else:
        banned_list = []
    candidates = [
        {"id": f"opt-{i}", "name": name} for i, name in enumerate(options, start=1)
    ]
    # 若只有 options、无封闭候选，candidates=options 本身（打分看 candidates）
    # item_id 仅金标内部键（默认 m1）；PCFBench 原版无比 item_id。
    # scorer 单条按过程名/按位对齐，pred item_id≠m1 不记弃权。
    item: dict[str, Any] = {
        "item_id": "m1",
        "options": options,
    }
    if banned_list:
        item["banned_substring"] = banned_list
    if material_name:
        item["material_name"] = material_name
    return {"candidates": candidates, "items": [item]}



def write_decomposition_case(
    out_dir: Path,
    *,
    case_id: str,
    row: dict[str, Any],
    task_meta: dict[str, str],
    dry_run: bool,
) -> dict[str, Any]:
    inp = row.get("input") or {}
    if not isinstance(inp, dict):
        inp = {}
    expected = row.get("expected_output") or {}
    components = [
        str(c).strip()
        for c in list((expected or {}).get("components") or [])
        if str(c).strip()
    ]
    # 题面-only：PCFBench 原版 user prompt；禁止自拟中文壳 / 来源脚注
    query_md = pcfbench_decomposition_user_prompt(inp)
    meta = {
        "case_id": case_id,
        "pcfbench_task": task_meta["pcfbench_task"],
        "pcfbench_id": row.get("id"),
        "license_note": "PCFBench CC BY-NC-SA 4.0。由 import_pcfbench_cases.py 生成；默认在 imported/ 不进 git。",
        "tags": ["imported", "pcfbench", task_meta["pcfbench_task"]],
        "difficulty": "unrated",
        "product_category": (row.get("metadata") or {}).get("product_category"),
        "raw_input": "input/pcfbench_input.json",
    }
    meta = {k: v for k, v in meta.items() if v is not None}
    truth = {"components": components}
    info = {
        "case_id": case_id,
        "kind": "decomposition",
        "n_components": len(components),
        "has_raw_input": True,
    }
    if dry_run:
        return info
    case_dir = out_dir / case_id
    (case_dir / "input").mkdir(parents=True, exist_ok=True)
    (case_dir / "truth").mkdir(parents=True, exist_ok=True)
    (case_dir / "eval" / "artifacts").mkdir(parents=True, exist_ok=True)
    (case_dir / "meta.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (case_dir / "input" / "query.md").write_text(query_md, encoding="utf-8")
    write_raw_input_json(case_dir, inp)
    legacy_md = case_dir / "input" / "reference.md"
    if legacy_md.exists() or legacy_md.is_symlink():
        legacy_md.unlink()
    (case_dir / "truth" / "decomposition.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (case_dir / "eval" / "artifacts" / "decomposition.json").write_text(
        json.dumps({"components": []}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (case_dir / "eval" / "events.jsonl").write_text("", encoding="utf-8")
    return info


def write_mapping_case(
    out_dir: Path,
    *,
    case_id: str,
    row: dict[str, Any],
    task_meta: dict[str, str],
    dry_run: bool,
) -> dict[str, Any]:
    inp = row.get("input") or {}
    if not isinstance(inp, dict):
        inp = {}
    expected = row.get("expected_output") or {}
    material = str(inp.get("material_name") or "").strip()
    options = list((expected or {}).get("options") or [])
    # 题面-only：官方 mapping user prompt；picklist 由 knowledge 挂载（金标只写 truth/）
    query_md = pcfbench_mapping_user_prompt(inp, options=None)
    meta = {
        "case_id": case_id,
        "pcfbench_task": task_meta["pcfbench_task"],
        "pcfbench_id": row.get("id"),
        "license_note": "PCFBench CC BY-NC-SA 4.0。由 import_pcfbench_cases.py 生成；默认在 imported/ 不进 git。",
        "tags": ["imported", "pcfbench", task_meta["pcfbench_task"]],
        "difficulty": "unrated",
        "product_category": (row.get("metadata") or {}).get("product_category"),
        "vagueness_severity": (row.get("metadata") or {}).get("vagueness_severity"),
        "raw_input": "input/pcfbench_input.json",
        "gold_truth": "truth/mapping.json",
    }
    meta = {k: v for k, v in meta.items() if v is not None}
    truth = mapping_truth(expected if isinstance(expected, dict) else {}, material)
    info: dict[str, Any] = {
        "case_id": case_id,
        "kind": "mapping",
        "n_options": len(options),
        "has_raw_input": True,
    }
    if not options:
        info["input_error"] = "missing_expected_options"
    if dry_run:
        return info
    case_dir = out_dir / case_id
    (case_dir / "input").mkdir(parents=True, exist_ok=True)
    (case_dir / "truth").mkdir(parents=True, exist_ok=True)
    (case_dir / "eval" / "artifacts").mkdir(parents=True, exist_ok=True)
    (case_dir / "meta.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (case_dir / "input" / "query.md").write_text(query_md, encoding="utf-8")
    write_raw_input_json(case_dir, inp)
    legacy_opts = case_dir / "input" / "options.json"
    if legacy_opts.exists() or legacy_opts.is_symlink():
        legacy_opts.unlink()
    exp_raw = {"options": options}
    banned = expected.get("banned_substring") if isinstance(expected, dict) else None
    if banned is not None:
        exp_raw["banned_substring"] = banned
    (case_dir / "truth" / "pcfbench_expected.json").write_text(
        json.dumps(exp_raw, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    legacy_md = case_dir / "input" / "reference.md"
    if legacy_md.exists() or legacy_md.is_symlink():
        legacy_md.unlink()
    (case_dir / "truth" / "mapping.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (case_dir / "eval" / "artifacts" / "mapping.json").write_text(
        json.dumps({"candidates": [], "items": []}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    (case_dir / "eval" / "events.jsonl").write_text("", encoding="utf-8")
    return info


def write_triage_case(
    out_dir: Path,
    *,
    case_id: str,
    row: dict[str, Any],
    task_meta: dict[str, str],
    dry_run: bool,
) -> dict[str, Any]:
    inp = row.get("input") or {}
    if not isinstance(inp, dict):
        inp = {}
    expected = row.get("expected_output") or {}
    market = inp.get("market") or {}
    market_name = str((market or {}).get("name") or "").strip()
    should_map = bool(expected.get("should_map"))
    # 题面-only：官方 triage user prompt；picklist 由 knowledge 挂载
    query_md = pcfbench_triage_user_prompt(inp, picklist_names=None)
    meta = {
        "case_id": case_id,
        "pcfbench_task": task_meta["pcfbench_task"],
        "pcfbench_id": row.get("id"),
        "license_note": "PCFBench CC BY-NC-SA 4.0。由 import_pcfbench_cases.py 生成；默认在 imported/ 不进 git。",
        "tags": ["imported", "pcfbench", task_meta["pcfbench_task"]],
        "difficulty": "unrated",
        "product_category": (row.get("metadata") or {}).get("product_category"),
        "raw_input": "input/pcfbench_input.json",
    }
    meta = {k: v for k, v in meta.items() if v is not None}
    truth = {
        "should_map": should_map,
        "candidate_name": market_name or None,
    }
    info: dict[str, Any] = {
        "case_id": case_id,
        "kind": "triage",
        "should_map": should_map,
        "has_raw_input": True,
    }
    if not (inp.get("market") or {}):
        info["input_error"] = "missing_market"
    if dry_run:
        return info
    case_dir = out_dir / case_id
    (case_dir / "input").mkdir(parents=True, exist_ok=True)
    (case_dir / "truth").mkdir(parents=True, exist_ok=True)
    (case_dir / "eval" / "artifacts").mkdir(parents=True, exist_ok=True)
    (case_dir / "meta.yaml").write_text(
        yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (case_dir / "input" / "query.md").write_text(query_md, encoding="utf-8")
    write_raw_input_json(case_dir, inp)
    legacy_md = case_dir / "input" / "reference.md"
    if legacy_md.exists() or legacy_md.is_symlink():
        legacy_md.unlink()
    (case_dir / "truth" / "triage.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (case_dir / "eval" / "artifacts" / "triage.json").write_text(
        json.dumps(
            {
                "should_map": should_map,
                "rationale": "placeholder",
                "candidate_name": market_name or None,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (case_dir / "eval" / "events.jsonl").write_text("", encoding="utf-8")
    return info



def import_task(
    task_key: str,
    *,
    cache_root: Path,
    out_root: Path,
    source: Path | None,
    limit: int | None,
    ids: set[str] | None,
    dry_run: bool,
    seed: int | None = None,
) -> dict[str, Any]:
    task_meta = TASK_MAP[task_key]
    jsonl = resolve_jsonl(task_key, cache_root, source)
    kind = task_meta["kind"]
    prefix = {"extract": "bom", "decomposition": "decomp", "mapping": "map", "triage": "triage"}.get(kind, kind)
    dest = out_root / task_meta["category"] / task_meta["subcategory"]
    written: list[dict[str, Any]] = []
    skipped = 0
    rows: list[dict[str, Any]] = []
    for row in iter_rows(jsonl):
        upstream = str(row.get("id") or "")
        if ids is not None and upstream not in ids:
            continue
        rows.append(row)
    if seed is not None and limit is not None:
        rng = random.Random(seed)
        if len(rows) > limit:
            rows = rng.sample(rows, limit)
        # else keep all; sample order not required when pool <= limit
    elif limit is not None:
        rows = rows[:limit]
    for row in rows:
        upstream = str(row.get("id") or "")
        case_id = slug_case_id(prefix, upstream)
        if kind == "extract":
            info = write_extract_case(
                dest,
                case_id=case_id,
                row=row,
                task_meta=task_meta,
                dry_run=dry_run,
                cache_root=cache_root,
            )
        elif kind == "decomposition":
            info = write_decomposition_case(
                dest, case_id=case_id, row=row, task_meta=task_meta, dry_run=dry_run
            )
        elif kind == "triage":
            info = write_triage_case(
                dest, case_id=case_id, row=row, task_meta=task_meta, dry_run=dry_run
            )
        else:
            info = write_mapping_case(
                dest, case_id=case_id, row=row, task_meta=task_meta, dry_run=dry_run
            )
        info["pcfbench_id"] = upstream
        case_path = dest / case_id
        if not dry_run and case_path.is_relative_to(REPO):
            info["path"] = str(case_path.relative_to(REPO))
        else:
            info["path"] = str(case_path)
        written.append(info)
    if ids is not None:
        got = {w["pcfbench_id"] for w in written}
        missing = ids - got
        if missing:
            skipped = len(missing)
    return {
        "task": task_key,
        "source": str(jsonl),
        "out": str(dest.relative_to(REPO) if dest.is_relative_to(REPO) else dest),
        "n_written": len(written),
        "n_id_miss": skipped,
        "seed": seed,
        "cases": written,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PCFBench cache/jsonl → .benchmark 案例树（默认 imported/，不进 git）"
    )
    parser.add_argument(
        "--task",
        action="append",
        choices=sorted(TASK_MAP),
        help="可重复；默认 task4 task5 task3；task1→decomposition；task2→triage",
    )
    parser.add_argument(
        "--cache-root",
        default=None,
        help="默认 .cache/benchmark 或 BENCHMARK_CACHE",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=None,
        help="jsonl 文件或含 task*.jsonl 的目录（覆盖 cache 查找）",
    )
    parser.add_argument(
        "--out-root",
        type=Path,
        default=DEFAULT_OUT,
        help="案例树根，默认 .benchmark/imported（gitignore）",
    )
    parser.add_argument("--limit", type=int, default=None, help="每 task 最多写 N 条")
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="与 --limit 同用：对候选行 Random(seed).sample；无 seed 则取前 N 条",
    )
    parser.add_argument(
        "--id",
        action="append",
        default=[],
        dest="ids",
        help="只导入这些上游 pcfbench id（可重复）",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    import os

    cache_raw = args.cache_root or os.environ.get("BENCHMARK_CACHE")
    cache_root = Path(cache_raw).expanduser() if cache_raw else DEFAULT_CACHE
    if not cache_root.is_absolute():
        cache_root = (REPO / cache_root).resolve()
    else:
        cache_root = cache_root.resolve()

    out_root = args.out_root
    if not out_root.is_absolute():
        out_root = (REPO / out_root).resolve()
    else:
        out_root = out_root.resolve()

    tasks = args.task or ["task4", "task5", "task3"]
    id_set = set(args.ids) if args.ids else None
    reports = []
    for task in tasks:
        reports.append(
            import_task(
                task,
                cache_root=cache_root,
                out_root=out_root,
                source=args.source,
                limit=args.limit,
                ids=id_set,
                dry_run=args.dry_run,
                seed=args.seed,
            )
        )
    knowledge_failures: list[dict[str, Any]] = []
    input_failures: list[dict[str, Any]] = []
    for rep in reports:
        for case in rep.get("cases") or []:
            if case.get("kind") == "extract" and case.get("knowledge_error"):
                knowledge_failures.append(
                    {
                        "case_id": case.get("case_id"),
                        "pcfbench_id": case.get("pcfbench_id"),
                        "source_url": case.get("source_url"),
                        "error": case.get("knowledge_error"),
                    }
                )
            if case.get("input_error"):
                input_failures.append(
                    {
                        "case_id": case.get("case_id"),
                        "pcfbench_id": case.get("pcfbench_id"),
                        "kind": case.get("kind"),
                        "error": case.get("input_error"),
                    }
                )
    n_fail = len(knowledge_failures) + len(input_failures)
    payload = {
        "ok": n_fail == 0,
        "dry_run": args.dry_run,
        "seed": args.seed,
        "limit": args.limit,
        "out_root": str(out_root.relative_to(REPO) if out_root.is_relative_to(REPO) else out_root),
        "tasks": reports,
        "knowledge_failures": knowledge_failures,
        "n_knowledge_failures": len(knowledge_failures),
        "input_failures": input_failures,
        "n_input_failures": len(input_failures),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if knowledge_failures:
        print(
            f"[import] {len(knowledge_failures)} extract case(s) missing document_text "
            "(official knowledge text).",
            file=sys.stderr,
        )
    if input_failures:
        print(
            f"[import] {len(input_failures)} case(s) missing required original input "
            "(no md fallback).",
            file=sys.stderr,
        )
    return 2 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
