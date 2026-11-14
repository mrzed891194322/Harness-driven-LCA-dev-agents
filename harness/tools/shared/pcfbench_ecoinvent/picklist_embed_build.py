"""Orchestrate batched picklist Gemini embedding with checkpoint resume (stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.tools.shared.pcfbench_ecoinvent.embed import (
    embed_entry_key,
    embed_texts_batch,
    gemini_model_name,
    gemini_output_dimension,
)
from harness.tools.shared.pcfbench_ecoinvent.npy import write_float32_2d
from harness.tools.shared.pcfbench_ecoinvent.paths import (
    default_embeddings_dir,
    default_keyfile,
    default_picklist_path,
    project_root,
)

PARTIAL_NAME = "embeddings_gemini.partial.jsonl"
PARTIAL_DONE_SUFFIX = ".done"
META_KEY = "_meta"

GEMINI_MODEL = gemini_model_name()
OUTPUT_DIM = gemini_output_dimension()


@dataclass(frozen=True, slots=True)
class PicklistRow:
    uuid: str
    text: str
    key: str


def clamp_batch_size(n: int) -> int:
    return max(1, min(100, n))


def picklist_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def material_embed_text(material: dict[str, Any]) -> str:
    activity_name = material["activity_name"]
    product_information = material.get("product_information", "") or ""
    return f"{activity_name} {product_information}".strip()


def load_picklist_rows(picklist: Path) -> list[PicklistRow]:
    rows: list[PicklistRow] = []
    with picklist.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            material = json.loads(line)
            text = material_embed_text(material)
            rows.append(
                PicklistRow(
                    uuid=str(material["activity_uuid_product_uuid"]),
                    text=text,
                    key=embed_entry_key(text),
                )
            )
    return rows


def partial_paths(out_dir: Path) -> tuple[Path, Path]:
    partial = out_dir / PARTIAL_NAME
    done = Path(str(partial) + PARTIAL_DONE_SUFFIX)
    return partial, done


def _meta_line(picklist_sha: str) -> dict[str, Any]:
    return {
        META_KEY: True,
        "model": GEMINI_MODEL,
        "dim": OUTPUT_DIM,
        "normalize": "l2",
        "picklist_sha256": picklist_sha,
    }


def load_partial_state(
    partial: Path,
    *,
    expected_meta: dict[str, Any],
) -> dict[str, list[float]]:
    """Return key -> vector from partial jsonl; raises if meta mismatches."""
    if not partial.is_file():
        return {}
    vectors: dict[str, list[float]] = {}
    lines = partial.read_text(encoding="utf-8").splitlines()
    if not lines:
        return {}
    try:
        first = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Corrupt partial metadata in {partial}") from exc
    if not first.get(META_KEY):
        raise RuntimeError(f"Partial file missing metadata header: {partial}")
    for field in ("model", "dim", "normalize", "picklist_sha256"):
        if first.get(field) != expected_meta.get(field):
            raise RuntimeError(
                "Partial checkpoint metadata does not match current run "
                f"({field}: {first.get(field)!r} vs {expected_meta.get(field)!r}). "
                "Use --reset to discard checkpoint or fix inputs."
            )
    for i, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            if i == len(lines):
                continue
            raise RuntimeError(f"Corrupt partial line {i} in {partial}") from None
        key = row.get("key")
        vec = row.get("vector")
        if not key or not isinstance(vec, list):
            if i == len(lines):
                continue
            raise RuntimeError(f"Invalid partial row at line {i}")
        if len(vec) != OUTPUT_DIM:
            raise RuntimeError(f"Invalid vector dim at line {i}")
        vectors[str(key)] = [float(x) for x in vec]
    return vectors


def _append_partial_rows(
    partial: Path,
    *,
    meta: dict[str, Any] | None,
    rows: list[tuple[str, str, list[float]]],
) -> None:
    """rows: (key, uuid, vector). meta written only when creating new file."""
    partial.parent.mkdir(parents=True, exist_ok=True)
    with partial.open("a", encoding="utf-8") as f:
        if meta is not None:
            f.write(json.dumps(meta, separators=(",", ":")) + "\n")
        for key, uuid, vector in rows:
            f.write(
                json.dumps(
                    {"key": key, "uuid": uuid, "vector": vector},
                    separators=(",", ":"),
                )
                + "\n"
            )
        f.flush()
        os.fsync(f.fileno())


def _atomic_replace(path: Path, write_fn) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    write_fn(tmp)
    os.replace(tmp, path)


def finalize_outputs(
    out_dir: Path,
    rows: list[PicklistRow],
    completed: dict[str, list[float]],
) -> None:
    uuids = [r.uuid for r in rows]
    vectors: list[list[float]] = []
    for row in rows:
        vec = completed.get(row.key)
        if vec is None:
            raise RuntimeError(f"Missing embedding for picklist row {row.uuid}")
        vectors.append(vec)

    npy = out_dir / "embeddings_gemini.npy"
    uuids_json = out_dir / "embeddings_gemini_uuids.json"
    model_txt = out_dir / "embedding_model_gemini.txt"

    def write_npy(p: Path) -> None:
        write_float32_2d(p, vectors)

    _atomic_replace(npy, write_npy)
    _atomic_replace(
        uuids_json,
        lambda p: p.write_text(json.dumps(uuids, indent=2) + "\n", encoding="utf-8"),
    )
    _atomic_replace(model_txt, lambda p: p.write_text(GEMINI_MODEL + "\n", encoding="utf-8"))


def mark_partial_done(out_dir: Path) -> None:
    partial, done = partial_paths(out_dir)
    if partial.is_file():
        os.replace(partial, done)


@dataclass(slots=True)
class BuildStats:
    done: int = 0
    total: int = 0
    started: float = 0.0


def run_build(
    *,
    repo: Path,
    picklist: Path | None = None,
    out_dir: Path | None = None,
    keyfile: Path | None = None,
    batch_size: int = 50,
    concurrency: int = 2,
    limit: int | None = None,
    dry_run: bool = False,
    reset: bool = False,
    partial_name: str = PARTIAL_NAME,
) -> int:
    picklist_path = picklist or default_picklist_path(repo)
    output_dir = out_dir or default_embeddings_dir(repo)
    key_path = keyfile or default_keyfile()
    batch_size = clamp_batch_size(batch_size)
    concurrency = max(1, concurrency)

    rows = load_picklist_rows(picklist_path)
    pick_sha = picklist_file_sha256(picklist_path)
    expected_meta = _meta_line(pick_sha)

    partial = output_dir / partial_name
    partial_done = Path(str(partial) + PARTIAL_DONE_SUFFIX)
    if reset:
        for p in (partial, partial_done):
            if p.is_file():
                p.unlink()

    if partial_done.is_file() and not partial.is_file():
        if dry_run:
            print("Checkpoint already finalized (.done); nothing to embed.")
            return 0

    try:
        completed = load_partial_state(partial, expected_meta=expected_meta)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    total = len(rows)
    missing_all = [r for r in rows if r.key not in completed]
    already = total - len(missing_all)
    missing = missing_all
    if limit is not None:
        missing = missing[: max(0, limit)]
    need = len(missing)

    if dry_run:
        print(
            f"dry-run: total={total} already_embedded={already} missing={need} "
            f"(batch_size={batch_size}, concurrency={concurrency})"
        )
        return 0

    if need == 0 and already == total:
        finalize_outputs(output_dir, rows, completed)
        mark_partial_done(output_dir)
        print(f"All {total} rows already embedded; wrote final artifacts.")
        return 0

    if not key_path.is_file() or key_path.stat().st_size == 0:
        print(
            f"Gemini API key file missing or empty at {key_path}",
            file=sys.stderr,
        )
        return 1

    write_meta = not partial.is_file()
    meta = expected_meta if write_meta else None

    stats = BuildStats(done=already, total=total, started=time.monotonic())
    lock = threading.Lock()

    def chunks() -> list[list[PicklistRow]]:
        out: list[list[PicklistRow]] = []
        batch: list[PicklistRow] = []
        for row in missing:
            batch.append(row)
            if len(batch) >= batch_size:
                out.append(batch)
                batch = []
        if batch:
            out.append(batch)
        return out

    batches = chunks()

    def process_batch(batch: list[PicklistRow]) -> None:
        texts = [r.text for r in batch]
        vectors = embed_texts_batch(texts, keyfile=key_path)
        if len(vectors) != len(batch):
            raise RuntimeError("Batch embed length mismatch")
        rows_out = [(r.key, r.uuid, v) for r, v in zip(batch, vectors, strict=True)]
        with lock:
            _append_partial_rows(partial, meta=None, rows=rows_out)
            for key, _uuid, vec in rows_out:
                completed[key] = vec
            stats.done += len(batch)
            elapsed = max(time.monotonic() - stats.started, 1e-6)
            rate = stats.done / elapsed
            remaining = stats.total - stats.done
            eta_s = remaining / rate if rate > 0 else 0.0
            print(
                f"embedded {stats.done}/{stats.total} "
                f"({rate:.2f} rows/s, ETA {eta_s / 60:.1f} min)",
                flush=True,
            )

    if meta is not None and batches:
        output_dir.mkdir(parents=True, exist_ok=True)
        with partial.open("w", encoding="utf-8") as f:
            f.write(json.dumps(meta, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())

    try:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(process_batch, b) for b in batches]
            for fut in as_completed(futures):
                fut.result()
    except Exception as exc:
        print(
            f"Batch embed failed after persisting partial checkpoint: {exc}\n"
            "Re-run the same command to resume.",
            file=sys.stderr,
        )
        return 1

    all_done = all(r.key in completed for r in rows)
    if limit is not None:
        print(f"limit={limit}: partial updated; skipping final npy write.")
        return 0

    if not all_done:
        print(
            f"Incomplete: {sum(1 for r in rows if r.key not in completed)}/{total} "
            "rows still missing.",
            file=sys.stderr,
        )
        return 1

    finalize_outputs(output_dir, rows, completed)
    mark_partial_done(output_dir)
    print(f"Wrote embeddings under {output_dir} rows={total} cols={OUTPUT_DIM}")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch-size", type=int, default=50)
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--reset", action="store_true")
    p.add_argument("--picklist", type=Path, default=None)
    p.add_argument("--out-dir", type=Path, default=None)
    p.add_argument("--keyfile", type=Path, default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    repo = project_root()
    return run_build(
        repo=repo,
        picklist=args.picklist,
        out_dir=args.out_dir,
        keyfile=args.keyfile,
        batch_size=args.batch_size,
        concurrency=args.concurrency,
        limit=args.limit,
        dry_run=args.dry_run,
        reset=args.reset,
    )