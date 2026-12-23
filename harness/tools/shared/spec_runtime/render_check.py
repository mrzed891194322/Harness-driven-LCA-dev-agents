"""Reproduce derived output from the host-authorized renderer and input slots."""

import hashlib
import json
from types import ModuleType

from backend.workflow.errors import ConfigError
from harness.tools.shared.spec_runtime.api import Finding
from harness.tools.shared.spec_runtime.package import _rel_pkg


def load_renderer(root, spec, name):
    block = spec.render[name]
    entry, function = block["entry"].split(":")
    script = _rel_pkg(root / spec.path, entry)
    source = script.read_bytes()
    if hashlib.sha256(source).hexdigest() != block["sha256"]:
        raise ConfigError("renderer hash mismatch (sha256 mismatch)")
    module = ModuleType("bound_renderer")
    module.__file__ = str(script)
    exec(compile(source, str(script), "exec"), module.__dict__)
    return getattr(module, function)


def render_consistency(root, spec, slot, paths, records=None):
    """``paths`` maps slot -> resolved file path (rev included)."""
    name = spec.outputs[slot]["render"]
    block = spec.render[name]
    renderer = load_renderer(root, spec, name)
    inputs = {k: json.loads(paths[k].read_bytes()) for k in block["inputs"]
              if paths.get(k) is not None or not spec.inputs.get(k, {}).get("optional")}
    actual = paths[slot].read_bytes()
    tail = actual.splitlines()[-1:] or [b""]
    prefix, suffix = b"<!-- harness-render ", b" -->"
    trailer = {}
    if tail[0].startswith(prefix) and tail[0].endswith(suffix):
        try:
            trailer = json.loads(tail[0][len(prefix) : -len(suffix)])
        except ValueError:
            trailer = {}
    hashes = {
        k: hashlib.sha256(
            json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        for k, v in inputs.items()
    }
    if isinstance(trailer, dict) and isinstance(trailer.get("inputs"), dict) and trailer["inputs"] != hashes:
        return [Finding("render_stale", "block", f"{slot} 的输入已改变，请重新渲染")]
    if actual != renderer(inputs).encode("utf-8"):
        return [Finding("render_mismatch", "block", f"{slot} 与当前输入的渲染字节不符")]
    if records is not None:
        record = dict(
            slot=slot,
            path=str(paths[slot]),
            inputs=hashes,
            renderer_sha256=block["sha256"],
            renderer=name,
            body_sha256=hashlib.sha256(actual).hexdigest(),
            schema_version=spec.version,
        )
        if isinstance(trailer, dict):
            record.update(
                {k: trailer[k] for k in ("body_sha256", "renderer", "schema_version") if k in trailer}
            )
        records.append(record)
    return []
