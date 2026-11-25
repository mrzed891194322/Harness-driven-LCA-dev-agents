# v5 workspace artifacts and revise-lca revisions (I-45)

## Layout
- `workspace/artifacts/plan/` — plan YAML from the /plan form (`main_plan.yaml`, `revise_plan.yaml`; `template_id` + `items`, no `references` key). Agents read whatever `*.yaml` / `*.md` is present here (injection merges them). `revise-lca` still writes its orchestration `plan_file` (often `revise_plan.md`) at run start. Read-only for agents during a run; full-lca start clears `revise_plan.*`.
- `workspace/artifacts/bom/references/` and `workspace/artifacts/mapping/references/` — user-uploaded BOM / LCI
  references copied from `harness/knowledge/uploads/{bom,lci}/` when a fresh workflow run starts (`prepare_fresh`).
  Knowledge-type uploads stay in `harness/knowledge/inputs/` (injected via knowledge rules, not copied here).
- `workspace/artifacts/<dir>/` — node deliverables (`bom/`, `mapping/`, `report/`); a node may write only the
  dirs of its `produces`.
- `workspace/runs/<node>/` — per-node status, submits; LCA formal workflows also keep host `feedback/` here (resume).
  bom-extract tiers put host feedback under `runs/_run/feedback/<run_key>/` (cleared with `_run` on `prepare_fresh`).
  `runs/_run/` — manifest, `events.jsonl`, `orchestrator.lock`, per-run deliverables (`artifacts/`), notes,
  checklists, feedback (bom-extract); `revisions.json` (revise runs).
- A results producer writes under `_results/<run_key>/<agent>/` in its artifact root. The host stores accepted snapshots in
  `workspace/runs/<run_key>/results/` and injects each open result into the addressed consumer's next turn.
  The run key includes `@rev<N>` for revisions. The results page and downloads exclude both intermediate directories.
- `workspace/tmp/` — scratch. Workflow sessions live at `tmp/pi-workflow/<run_id>/<node_run_key>.<agent>/session.jsonl`; the sibling `submit_context.json` is refreshed on each turn. Each role retains its session through review, host-check and transport retries; roles and runs have separate histories. Live sessions are released together when the workflow finishes.

A fresh full-lca clears `artifacts/` (except `README.md`), `runs/` (keeps the lock) and `tmp/`.

For benchmark `lci-triage-04`, executor and reviewer use
`workspace/runs/lci-triage-04/executor/checklist.json`. `copy_result_tree` promotes this file to
`runs/_run/notes/lci-triage-04/executor/checklist.json` relative to the case/run result directory.
The deliverable remains `artifacts/triage/triage.json`; a missing checklist is skipped during copy.

## revise-lca: rev files next to the originals
- No `artifacts/previous/`. A fresh revise keeps every artifact untouched (it clears only `runs/` and `tmp/`).
- Unit of revision = one entry directly inside a produce dir: a file (`bom/bom.json`, `bom/bom.md`,
  `report/results.json`) or a dir (`mapping/LCI/`, `report/raw/`). The original is rev 0.
- Revision N is written next to the original with `.rev<N>` before the extension:
  `bom.rev1.json`, `bom.rev1.md`, `LCI.rev1/`, `lca_report.rev2.md`, `raw.rev2/`. Paths inside the files use the
  rev'd names (e.g. `results.rev1.json` → `raw.rev1/...`).
- N allocation: at the start of a fresh revise run, per produce entry, N = 1 + the highest existing rev of that
  entry (`backend/v5/revisions.py: allocate`). Companions in the same dir use the same N. Saved in
  `runs/_run/revisions.json` and the manifest `revisions` field (event `revisions_allocated`).
- Resume (`/api/workflow/resume`, 重跑本轮) reloads `revisions.json` and reuses the same N; the interrupted node's rev-N
  entries are cleared and rewritten, originals and other revs stay.
- Before a fresh revise, rev-N entries of nodes that did not pass in the last revise run are deleted
  (event `revision_dropped`), so "latest" never points at a half-written revision. Passed revisions stay.
- Inputs: each `requires` path resolves at node start to the latest version (highest rev, else original). Inside
  the node's own produce dir it resolves to the latest *below* its N (bom-revise rev 2 reads `bom.rev1.json`;
  mapping-revise reads this run's `bom.rev2.json`). Event `node_paths` records the resolved requires/produces.
- produces/checks/specs: the node's `produces` paths are rewritten to rev N, so host checks, JSON-schema checks,
  the submit tool's produces file and `<deliverable_*>` all use the rev'd path. `<deliverable_*>` adds the
  renaming rule for companion files.
- Write guard: rev N entries are writable; every existing original / other rev in the produce dirs is in
  `denied_write_globs` (beats write globs in pi PathGuard).
- `revision` is host-set on the node copy; a node YAML with `revision:` is a config error.
- /results lists rev files with the originals under 最终交付 (old 599ed0a style, no 上一版 tab).
