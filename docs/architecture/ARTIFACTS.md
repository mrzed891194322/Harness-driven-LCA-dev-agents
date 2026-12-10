# Workspace artifacts and revise-lca revisions (I-45; layout updated for harness-arch-v6)

## Layout
- `workspace/input/plan/` — plan YAML from the /plan form (`main_plan.yaml`, `revise_plan.yaml`; `template_id` + `items`, no `references` key). Agents read whatever `*.yaml` / `*.md` is present here (injection merges them). `revise-lca` writes its orchestration `plan_file` (`revise_plan.yaml`) at run start. Read-only for agents during a run; full-lca start clears `revise_plan.*`.
- `workspace/artifacts/bom/references/` and `workspace/artifacts/mapping/references/` — user-uploaded BOM / LCI
  references copied from `harness/knowledge/uploads/{bom,lci}/` when a fresh workflow run starts (`prepare_fresh`).
  Knowledge-type uploads are kept in staging `.local/input-staging/knowledge/` and copied to `workspace/input/knowledge/` at fresh start.
- `workspace/artifacts/<dir>/` — node deliverables (`bom/`, `mapping/`, `report/`); a node may write only the
  dirs of its `produces`.
- `workspace/runs/<workflow>/<node>[@rev<N>]/` — per-node run dir (D22 O6; two workflows never share a node dir):
  - `<agent>/` — one dir per agent; only that agent reads it, and only writers (agents with `writes`) write it.
    The orchestrator's `deliver` archive is `<orchestrator>/attempt_N/submit.json`.
  - `messages/` — host-owned `send` log and `files/` grants; `messages/check_failures/round_N.md` holds host
    `<check_failure>` feedback. Other agents' files are readable only through a message `files` grant.
  - Reserved names (cannot be agent ids): `messages`, `results`, `_run`, `status`, `attempt_*`, `host`, and the exit names.
- `workspace/runs/_run/` — manifest, `events.jsonl`, `orchestrator.lock`, notes, `sessions/` (injection mirror),
  `revisions.json` (revise runs).
- The former `results` delivery form (`_results/` area, `<result>` blocks) is removed (D8).
- `workspace/tmp/` — scratch. Workflow sessions live at `tmp/pi-workflow/<run_id>/<session_key>/session.jsonl` (`/` in the key replaced by `__`). Each role retains its session through review, host-check and transport retries; roles and runs have separate histories. Live sessions are released together when the workflow finishes.

A fresh full-lca clears `artifacts/` (except `README.md`), `runs/` (keeps the lock) and `tmp/`.

The `.benchmark` workflows (e.g. `lci-triage-04`) are not yet ported to v6 packages; their old checklist layout is
not documented here.

## revise-lca: rev files next to the originals
- No `artifacts/previous/`. A fresh revise keeps every artifact untouched (it clears only `runs/` and `tmp/`).
- Unit of revision = one entry directly inside a produce dir: a file (`bom/bom.json`, `bom/bom.md`,
  `report/results.json`) or a dir (`mapping/LCI/`, `report/raw/`). The original is rev 0.
- Revision N is written next to the original with `.rev<N>` before the extension:
  `bom.rev1.json`, `bom.rev1.md`, `LCI.rev1/`, `lca_report.rev2.md`, `raw.rev2/`. Paths inside the files use the
  rev'd names (e.g. `results.rev1.json` → `raw.rev1/...`).
- N allocation: at the start of a fresh revise run, per produce entry, N = 1 + the highest existing rev of that
  entry (`backend/workflow/revisions.py: allocate`). Companions in the same dir use the same N. Saved in
  `runs/_run/revisions.json` and the manifest `revisions` field (event `revisions_allocated`).
- Resume (`/api/workflow/resume`, 重跑本轮) reloads `revisions.json` and reuses the same N; the interrupted node's rev-N
  entries are cleared and rewritten, originals and other revs stay.
- Before a fresh revise, rev-N entries of nodes that did not pass in the last revise run are deleted
  (event `revision_dropped`), so "latest" never points at a half-written revision. Passed revisions stay.
- Inputs: each `requires` path resolves at node start to the latest version (highest rev, else original). Inside
  the node's own produce dir it resolves to the latest *below* its N (bom-revise rev 2 reads `bom.rev1.json`;
  mapping-revise reads this run's `bom.rev2.json`). Event `node_paths` records the resolved requires/produces.
- produces/checks/specs: the node's `produces` paths are rewritten to rev N, so host checks, JSON-schema checks,
  the `deliver(submit)` gate and the product `<spec>` section all use the rev'd path; the section adds the
  renaming rule for companion files.
- Write guard: rev N entries are writable; every existing original / other rev in the produce dirs is in
  `denied_write_globs` (beats write globs in pi PathGuard).
- `revision` is host-set on the node copy; a `node.yaml` with `revision:` is rejected by the strict key set.
- /results lists rev files with the originals under 最终交付 (old 599ed0a style, no 上一版 tab).
