"""Execute a hash-locked renderer for one derived slot."""
import json
import os
from pathlib import Path
import tempfile

from backend.workflow.config import ConfigError
from harness.tools.mcp.harness_work.tools.scaffold import slot_target
from harness.tools.shared.spec_runtime.render_check import load_renderer


def render(work, slot):
    if not work.context["is_writer"]:
        raise PermissionError("render requires a derived output slot")
    try:
        spec, output, target = slot_target(work, slot)
    except ConfigError as exc:
        if "sha256 mismatch" in str(exc):
            raise ValueError("renderer hash mismatch") from exc
        raise
    if output.get("role") != "derived":
        raise PermissionError("render requires a derived output slot")
    path = work.guard.write_target(target)
    name = output["render"]
    block = spec.render[name]
    inputs = {}
    for key in block["inputs"]:
        _, _, src = slot_target(work, key)
        if not work.guard.can_read(src):
            raise PermissionError(src)
        inputs[key] = json.loads(src.read_text(encoding="utf-8"))
    text = load_renderer(work.root, spec, name)(inputs)
    if not isinstance(text, str):
        raise ValueError("renderer must return text")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(text.encode("utf-8"))
            tmp.flush()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    record = {"slot": slot, "renderer": name, "renderer_sha256": block["sha256"], "path": str(path)}
    if log_path := work.env.get("WORKFLOW_RENDER_EVENTS_FILE", "").strip():
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as events:
            events.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record
