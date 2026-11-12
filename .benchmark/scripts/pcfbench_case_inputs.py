"""PCFBench T1/T2/T3 case input boundaries: agent-visible vs truth-only."""

from __future__ import annotations

from pathlib import Path

# Never attach to agent knowledge (gold / scorer-only).
AGENT_BLOCKED_INPUT_NAMES: frozenset[str] = frozenset(
    {
        "options.json",
        "gold_options.json",
        "expected_options.json",
        "truth_options.json",
    }
)

# Optional diagnostic copies under truth/ (not staged).
TRUTH_ONLY_INPUT_ALIASES: frozenset[str] = frozenset({"pcfbench_expected.json"})


def is_mapping_workflow(workflow: str) -> bool:
    wf = (workflow or "").casefold()
    return "mapping" in wf


def is_triage_workflow(workflow: str) -> bool:
    wf = (workflow or "").casefold()
    return "triage" in wf


def is_lci_pcfbench_workflow(workflow: str) -> bool:
    return is_mapping_workflow(workflow) or is_triage_workflow(workflow)


def is_pcfbench_knowledge_picklist_profile(workflow: str) -> bool:
    """01 singleshot: picklist via staged knowledge, not inline in query.md."""
    wf = (workflow or "").strip()
    if wf in ("lci-triage-01", "lci-mapping-01"):
        return True
    return wf.endswith("-01") and wf.startswith("lci-") and (
        is_triage_workflow(wf) or is_mapping_workflow(wf)
    )


def is_pcfbench_agentic_profile(workflow: str) -> bool:
    wf = (workflow or "").strip()
    return wf.endswith("-04") and wf.startswith("lci-") and (
        is_triage_workflow(wf) or is_mapping_workflow(wf)
    )


def stages_picklist_knowledge(workflow: str) -> bool:
    """01 and 04: vendored ecoinvent_picklist.jsonl as knowledge (identical query.md)."""
    return is_pcfbench_knowledge_picklist_profile(workflow) or is_pcfbench_agentic_profile(
        workflow
    )


PICKLIST_KNOWLEDGE_NAME = "ecoinvent_picklist.jsonl"


def agent_visible_input_files(*, workflow: str, input_dir: Path) -> list[Path]:
    """Return input files safe to upload for PCFBench LCI / decomposition cases."""
    if not input_dir.is_dir():
        return []
    wf = workflow or ""
    is_extract = "extract" in wf
    if is_extract:
        ref = input_dir / "reference.md"
        return [ref] if ref.is_file() and ref.stat().st_size > 0 else []

    raw: list[Path] = []
    pcf = input_dir / "pcfbench_input.json"
    if pcf.is_file() and pcf.stat().st_size > 0:
        raw.append(pcf)

    # Legacy imports may still have input/options.json on disk — never stage it.
    if is_mapping_workflow(wf):
        return raw

    if is_triage_workflow(wf) or "decomposition" in wf:
        return raw

    # Synthetic / other: allow explicit BOM-like files (caller may extend).
    return raw


def legacy_gold_leak_paths(input_dir: Path) -> list[Path]:
    """Paths that indicate pre-protocol imports (gold under input/)."""
    if not input_dir.is_dir():
        return []
    return [
        p
        for name in AGENT_BLOCKED_INPUT_NAMES
        if (p := input_dir / name).is_file() and p.stat().st_size > 0
    ]
