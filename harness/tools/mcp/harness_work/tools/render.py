"""Execute a hash-locked renderer for one derived slot."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import ModuleType

from harness.tools.mcp.harness_work.tools.scaffold import slot_target
from harness.tools.shared.spec_runtime.package import _rel_pkg


def render(work, slot):
    spec, output, target = slot_target(work, slot)
    if not work.context["is_writer"] or output.get("role") != "derived":
        raise PermissionError("render requires a derived output slot")
    path = work.guard.write_target(target)
    name = output["render"]
    block = spec.render[name]
    entry, function = block["entry"].split(":")
    script = _rel_pkg(work.root / spec.path, entry)
    source = script.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest != block["sha256"]:
        raise ValueError("renderer hash mismatch")
    inputs = {}
    for key in block["inputs"]:
        _, _, src = slot_target(work, key)
        if not work.guard.can_read(src):
            raise PermissionError(src)
        inputs[key] = json.loads(src.read_text(encoding="utf-8"))
    module = ModuleType("bound_renderer")
    exec(compile(source, str(script), "exec"), module.__dict__)
    text = getattr(module, function)(inputs)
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
    record = {"slot": slot, "renderer": name, "renderer_sha256": digest, "path": str(path)}
    if log_path := work.env.get("WORKFLOW_RENDER_EVENTS_FILE", "").strip():
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as events:
            events.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record
