"""Read-only picklist lookup. Does not decide a mapping and does not write."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from harness.tools.shared.pcfbench_ecoinvent.library import MaterialLibrary
from harness.tools.shared.pcfbench_ecoinvent.models import PicklistMaterial
from harness.tools.shared.pcfbench_ecoinvent.paths import default_picklist_path

_FORBIDDEN_PARTS = frozenset(
    {"truth", "options", "banned", "gold", "expected", "expected_output"}
)
_STOP = frozenset("a an the of for and or to in on market kg".split())
_COMPOSITE_RE = re.compile(
    r"\b(?:mixture|blend|assembly|kit)\b|混合物|总成|套件|多功能",
    re.IGNORECASE,
)
_PURCHASE_RE = re.compile(
    r"\b(?:purchase|purchased|procurement|bought)\b|采购",
    re.IGNORECASE,
)
_WASTE_RE = re.compile(r"(?<![a-z])(?:waste|wastes)(?![a-z])|废物|废料", re.IGNORECASE)
_TREATMENT_RE = re.compile(r"treatment of|waste treatment", re.IGNORECASE)
_DRY = frozenset({"dry", "dried", "anhydrous", "powder", "solid"})
_WET = frozenset({"wet", "aqueous", "liquid", "solution", "dissolved"})
_CONC_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_DILUTE_RE = re.compile(r"\b(?:dilute|diluted)\b", re.IGNORECASE)
_CONCENTRATE_RE = re.compile(r"\b(?:concentrate|concentrated)\b", re.IGNORECASE)
_STAGES = (
    ("extraction", re.compile(r"\b(?:extraction|mining|quarrying)\b", re.IGNORECASE)),
    ("refining", re.compile(r"\b(?:refining|refined)\b", re.IGNORECASE)),
    ("forming", re.compile(r"\b(?:rolled|forged|drawn|extruded|moulded|molded)\b", re.IGNORECASE)),
    ("formulation", re.compile(r"\b(?:formulation|formulated)\b", re.IGNORECASE)),
    ("waste_treatment", _TREATMENT_RE),
)


def check_picklist(
    question_text: str = "",
    candidate_names: list[str] | None = None,
    deliverable_path: str = "",
) -> dict[str, Any]:
    """Look up names and mark pending-verification risks.

    Arguments are the question text, candidate names, and an optional
    deliverable path. There is no parameter for a predetermined answer,
    option list, or banned list. Paths under truth, options, banned, gold,
    or expected are not read. The result does not assert a boolean decision
    and does not require reject.
    """
    if not isinstance(question_text, str):
        return _unavailable("question_text must be a string")
    names, name_error = _coerce_names(candidate_names)
    if name_error:
        return _unavailable(name_error)
    if not isinstance(deliverable_path, str):
        return _unavailable("deliverable_path must be a string")

    library, library_error = _load_library()
    if library_error:
        return _unavailable(library_error)

    delivered, deliverable_state = _read_delivered(deliverable_path)
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name in delivered:
        if name in seen:
            continue
        seen.add(name)
        entries.append(_exact_entry(library, name, "delivered"))
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        entries.append(_exact_entry(library, name, "candidate"))

    supplemented: list[dict[str, Any]] = []
    for entry in entries:
        if entry["found"]:
            continue
        closest, generic = _related(library, entry["requested_name"])
        if closest is not None:
            supplemented.append(_row_entry(entry["requested_name"], "closest_specific", closest))
        if generic is not None:
            supplemented.append(_row_entry(entry["requested_name"], "generic_fallback", generic))
    entries.extend(supplemented)

    return {
        "status": "checked",
        "read_only": True,
        "mutated": False,
        "forces_reject": False,
        "deliverable": deliverable_state,
        "entries": entries,
        "risks": _risks(question_text, entries),
    }


def _unavailable(detail: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "read_only": True,
        "mutated": False,
        "forces_reject": False,
        "deliverable": "skipped",
        "entries": [],
        "risks": [{"level": "pending_verification", "code": "unavailable", "detail": detail}],
    }


def _coerce_names(value: object) -> tuple[list[str], str]:
    if value is None:
        return [], ""
    if isinstance(value, str):
        text = value.strip()
        return ([text] if text else []), ""
    if not isinstance(value, list):
        return [], "candidate_names must be a list of strings"
    names: list[str] = []
    for item in value:
        if not isinstance(item, str):
            return [], "candidate_names must be a list of strings"
        text = item.strip()
        if text:
            names.append(text)
    return names, ""


def _load_library() -> tuple[MaterialLibrary | None, str]:
    raw = os.environ.get("PCFB_ECOINVENT_PICKLIST", "").strip()
    path = Path(raw).expanduser() if raw else default_picklist_path()
    if not path.is_file():
        return None, "picklist file is not available"
    return MaterialLibrary.load_picklist(path), ""


def _forbidden(path: str) -> bool:
    for part in path.replace("\\", "/").split("/"):
        token = part.strip().lower()
        if not token:
            continue
        stem = token.rsplit(".", 1)[0]
        if token in _FORBIDDEN_PARTS or stem in _FORBIDDEN_PARTS:
            return True
    return False


def _root() -> Path:
    raw = os.environ.get("WORKFLOW_ARTIFACTS_ROOT", "").strip()
    if raw:
        return Path(raw).resolve()
    return Path.cwd().resolve()


def _read_delivered(raw_path: str) -> tuple[list[str], str]:
    text = raw_path.strip()
    if not text:
        return [], "skipped"
    if _forbidden(text):
        return [], "refused"
    root = _root()
    candidate = Path(text)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (root / candidate).resolve()
        if not _under(resolved, root) and text.startswith("artifacts/"):
            resolved = (root / text[len("artifacts/") :]).resolve()
    if _forbidden(str(resolved)) or not _under(resolved, root):
        return [], "refused"
    if not resolved.is_file():
        return [], "absent"
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], "absent"
    return _names_from_payload(payload), "read"


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _names_from_payload(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    names: list[str] = []
    for key in ("candidate_name", "process_name", "reference_product_name"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            names.append(value.strip())
    items = payload.get("items")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("process_name", "candidate_name", "reference_product_name"):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    names.append(value.strip())
    return names


def _exact_entry(library: MaterialLibrary, name: str, role: str) -> dict[str, Any]:
    matches = library.get_materials_by_reference_product_name(name)
    return {
        "role": role,
        "requested_name": name,
        "found": bool(matches),
        "matches": [_public_row(item) for item in matches],
    }


def _row_entry(requested: str, role: str, material: PicklistMaterial) -> dict[str, Any]:
    return {
        "role": role,
        "requested_name": requested,
        "found": True,
        "matches": [_public_row(material)],
    }


def _public_row(material: PicklistMaterial) -> dict[str, str]:
    return {
        "reference_product_name": material.reference_product_name,
        "activity_name": material.activity_name,
        "product_information": material.product_information,
    }


def _tokens(text: str) -> list[str]:
    parts = re.split(r"[^0-9a-zA-Z\u4e00-\u9fff]+", text.casefold())
    return [part for part in parts if len(part) > 1 and part not in _STOP]


def _related(
    library: MaterialLibrary, requested: str
) -> tuple[PicklistMaterial | None, PicklistMaterial | None]:
    req = set(_tokens(requested))
    if not req:
        return None, None
    scored: list[tuple[int, int, int, PicklistMaterial]] = []
    for index, material in enumerate(library._materials_in_order):  # noqa: SLF001
        if material.reference_product_name == requested:
            continue
        tokens = _tokens(material.reference_product_name)
        overlap = len(req & set(tokens))
        if overlap <= 0:
            continue
        scored.append((overlap, len(tokens), index, material))
    if not scored:
        return None, None
    closest = max(scored, key=lambda item: (item[0], item[1], -item[2]))
    generic = min(scored, key=lambda item: (item[1], -item[0], item[2]))
    if generic[3] is closest[3] or generic[1] >= closest[1]:
        return closest[3], None
    return closest[3], generic[3]


def _risks(question: str, entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    risks: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(code: str, requested: str, detail: str) -> None:
        key = (code, requested)
        if key in seen:
            return
        seen.add(key)
        risks.append(
            {
                "level": "pending_verification",
                "code": code,
                "requested_name": requested,
                "detail": detail,
            }
        )

    for entry in entries:
        requested = str(entry["requested_name"])
        if entry["role"] in {"closest_specific", "generic_fallback"}:
            add(
                "exact_name_absent",
                requested,
                "清单没有逐字名称。通用兜底和最贴近的专名只是并排材料，不是确认匹配。",
            )
            continue
        if not entry["found"]:
            add("name_not_in_picklist", requested, "该名称不是清单中的逐字 reference_product_name。待核实。")
            continue
        if entry["role"] not in {"delivered", "candidate"}:
            continue
        for match in entry["matches"]:
            _row_risks(question, requested, match, add)
    return risks


def _row_risks(question: str, requested: str, match: dict[str, str], add: Any) -> None:
    blob = "\n".join(
        (
            match["reference_product_name"],
            match["activity_name"],
            match["product_information"],
        )
    )
    if _COMPOSITE_RE.search(question) and not _COMPOSITE_RE.search(blob):
        add(
            "composite_vs_single",
            requested,
            "题面像复合整体，候选更像单一物质。待核实，不是结论。",
        )
    if _forms_conflict(question, blob) or _concentration_conflict(question, blob) or _stage_conflict(question, blob):
        add(
            "form_stage_or_concentration",
            requested,
            "题面与候选在形态、浓度或制造阶段上有已写明的差异。待核实，不是结论。",
        )
    question_waste = _WASTE_RE.search(question) is not None
    row_waste = _WASTE_RE.search(blob) is not None or _TREATMENT_RE.search(blob) is not None
    if _PURCHASE_RE.search(question) and not question_waste and row_waste:
        add(
            "waste_vs_procurement",
            requested,
            "题面像采购，候选像废物流或处理活动。待核实，不是结论。",
        )
    elif question_waste and not row_waste:
        add(
            "waste_vs_procurement",
            requested,
            "题面像废物流，候选不像废物或处理活动。待核实，不是结论。",
        )


def _form_groups(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    found: set[str] = set()
    if tokens & _DRY:
        found.add("dry")
    if tokens & _WET:
        found.add("wet")
    return found


def _forms_conflict(question: str, blob: str) -> bool:
    left = _form_groups(question)
    right = _form_groups(blob)
    return len(left) == 1 and len(right) == 1 and left != right


def _concentration_conflict(question: str, blob: str) -> bool:
    left = [float(item) for item in _CONC_RE.findall(question)]
    right = [float(item) for item in _CONC_RE.findall(blob)]
    if left and right and min(abs(a - b) for a in left for b in right) >= 20:
        return True
    left_dilute = _DILUTE_RE.search(question) is not None
    right_dilute = _DILUTE_RE.search(blob) is not None
    left_conc = _CONCENTRATE_RE.search(question) is not None
    right_conc = _CONCENTRATE_RE.search(blob) is not None
    return (left_dilute and right_conc and not left_conc and not right_dilute) or (
        left_conc and right_dilute and not left_dilute and not right_conc
    )


def _stages(text: str) -> set[str]:
    return {name for name, pattern in _STAGES if pattern.search(text)}


def _stage_conflict(question: str, blob: str) -> bool:
    left = _stages(question)
    right = _stages(blob)
    return bool(left) and bool(right) and left.isdisjoint(right)
