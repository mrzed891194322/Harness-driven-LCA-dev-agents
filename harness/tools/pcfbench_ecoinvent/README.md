# pcfbench_ecoinvent MCP

Agentic T2/T3 (workflow profiles `lci-triage-04` / `lci-mapping-04`): `search_ecoinvent` and `inspect_ecoinvent` over the vendored PCFBench ecoinvent picklist.

## Credentials

Vector search embeds queries live with **Gemini `gemini-embedding-001`** (768-d, L2-normalised) via REST. The raw key string is **not** copied into this MCP server's `env`; only `PCFB_ECOINVENT_KEYFILE` (path) is set by `pi_driver`.

1. Put the key in a file with mode **0600** advised; default `~/.config/harness-agent-lca/pcfbench-ecoinvent-gemini.key` (user supplies later; no read at doc time).
2. Optional host override: `PCFB_ECOINVENT_KEYFILE` → that path.
3. Keep the file **outside** agent PathGuard read/write globs where possible; this reduces accidental model reads but is **not** a proof of OS-level secret isolation. `pi_driver` starts **one stdio MCP server per role session** (executor and reviewer each get their own binding); both use this **same package** (`main.py`), and **search** + **inspect** are implemented in every server instance. On `lci-triage-04` and `lci-mapping-04`, the reviewer whitelist is `search_ecoinvent` and `inspect_ecoinvent` (the same read-only MCP tools as the executor). That whitelist is not OS process isolation—do not assume one cross-role server or full secret isolation. The raw key is read only inside `encode_query` for live vector search; the host injects **only** `PCFB_ECOINVENT_KEYFILE` (path) into this pack’s binding env.

**Do not export `GEMINI_API_KEY` / `GEMINI_*` / `GOOGLE_*` / `*_API_KEY` in the backend shell for unrelated reasons.** `src/backend/pi_client/env.py` forwards those prefixes to pi-runtime and **every** stdio MCP child. Prefer the key file for this pack only; any exported model keys still reach other MCP servers.

Keyword-only searches work without a key. If `vector_queries` is non-empty and the key or embeddings cache is missing, the tool returns an explicit error (no silent keyword fallback).

Implementation uses **stdlib only** (no NumPy / google-genai in the MCP pack).

## Embeddings cache

Precomputed picklist embeddings live under `.cache/benchmark/pcfbench/ecoinvent/` (`embeddings_gemini.npy`, `embeddings_gemini_uuids.json`, `embedding_model_gemini.txt`). Build them with:

```bash
python .benchmark/scripts/build_ecoinvent_picklist_embeddings.py
```

Do not commit the cache; it is not model-readable (not in PathGuard read globs). `.npy` files are standard NumPy v1/v2 float32 layout; this pack reads them with a tiny stdlib parser.

## Per-case tracker state

`PCFB_ECOINVENT_STATE_FILE` is set by the host per role session under that role’s `agent_dir` (e.g. `{node_run_dir}/executor/pcfbench_ecoinvent_tracker.json` for executor). Search updates the tracker file; **`inspect_ecoinvent` does not mutate it** (it only appends to the call log below). If a reviewer session ever materialises a tracker file, it lives under `{node_run_dir}/reviewer/`—separate from executor state. Executor dedup memory persists across re-dispatched executor turns within one case run.

## Search output (backward compatible)

`search_ecoinvent` still returns `search_results` (new reference-product names, same order and membership as before for the same queries). Two keys are added alongside it:

- `candidates`: one entry per new row with `reference_product_name`, `product_information_excerpt` (first ~200 chars, whitespace-cut; screening only — use `inspect_ecoinvent` for the full text) and `matched_by` route keys.
- `routes`: maps each route key prefix to its query. Keys are `kw<i>:name` (phrase in name), `kw<i>:info` (phrase in product_information), `kw<i>:name_tokens` (multi-word query: every word starts a word in the name, any order; only appended after the first two routes when the cap still has room) and `vec<j>` (j-th vector query).

Several `keyword_queries` in one call act as separate retrieval routes (literal term, named alternative, material family / generic function, processing form) and are merged without duplicates. No query vocabulary or case-specific mapping is built in.

## Call log (offline audit)

When `PCFB_ECOINVENT_STATE_FILE` is set, every `search_ecoinvent` / `inspect_ecoinvent` call appends one JSON line to `pcfbench_ecoinvent_calls.jsonl` next to the tracker state file (per role: `{node_run_dir}/executor/` or `{node_run_dir}/reviewer/`). Rows hold the queries, route keys and returned names (search) or requested / found / missing names (inspect). The log never changes tool output, and a write failure is only logged as a warning. `.benchmark/scripts/run_batch.py` copies it into each case result for the offline ledger.
