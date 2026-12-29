"""The stock mapping node with a scripted loopback model and one synthetic provider."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend.lca import mapping_receipts, pi, runner
from backend.lca.planning import Plan, resolve
from backend.lca.storage import atomic_json
from backend.pi_client.process import PiRuntimeClient

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = "provider_" + "e" * 24
CONTROL = "mcp__harness_control__"


def _loopback(calls, requests):
    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            n = len(requests)
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            requests.append(body)
            op, args = (
                calls[n]
                if n < len(calls)
                else ("pause", {"reason": "unexpected request"})
            )
            if callable(args):
                args = args(
                    json.loads(body["messages"][-1]["content"])
                    if body["messages"][-1]["role"] == "tool"
                    else {}
                )
            fn = {"name": CONTROL + op, "arguments": json.dumps(args)}
            delta = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"index": 0, "type": "function", "id": f"step-{n}", "function": fn}
                ],
            }
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for data, finish in ((delta, None), ({}, "tool_calls")):
                packet = {
                    "id": f"stream-{n}",
                    "model": "fixture",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "choices": [{"index": 0, "delta": data, "finish_reason": finish}],
                }
                self.wfile.write(("data: " + json.dumps(packet) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    return ThreadingHTTPServer(("127.0.0.1", 0), Model)


@pytest.mark.skipif(not (ROOT / "node_modules/tsx").is_dir(), reason="requires npm ci")
@pytest.mark.parametrize("long_return", [False, True])
def test_mapping_proposal_and_unit_conversion(tmp_path, monkeypatch, long_return):
    """Use the real LangGraph, role grants, Pi and stdio MCPs, but no external queries."""
    shutil.copytree(ROOT / "harness", tmp_path / "harness")
    (tmp_path / "src").symlink_to(ROOT / "src", target_is_directory=True)
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "config.toml").touch()
    job = runner.Runner(tmp_path, "offline")
    folder = job.p.path / "sources" / "meter"
    raw = b"purchased ink: 3750 g"
    atomic_json(
        folder / "info.json",
        dict(
            id="meter",
            name="meter.txt",
            note="",
            size=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
        ),
    )
    (folder / "raw").write_bytes(raw)
    stage = runner.stage

    def seed(root, archive, task, run_id):
        work = stage(root, archive, task, run_id)
        atomic_json(
            mapping_receipts.directory(work, run_id) / f"{RECEIPT}.json",
            dict(
                ok=True,
                provider_receipt_id=RECEIPT,
                process_id="dry-ink-process",
                process_name="fixture supply",
                flow_id="ink",
                flow_name="printing ink",
                unit="kg",
                reference_amount=1,
                transport_inputs={"status": "none_detected"},
            ),
        )
        return work

    monkeypatch.setattr(runner, "stage", seed)
    monkeypatch.setenv("PI_RUNTIME_MOCK", "0")
    monkeypatch.setenv("PI_MCP_CREATE_ATTEMPTS", "1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    runtime = PiRuntimeClient(ROOT, private=True)
    monkeypatch.setattr(pi, "shared_runtime", lambda root: runtime)
    calls = [
        ("read", {}),
        ("read", {"source": "S1"}),
        (
            "map_record",
            dict(
                id="ink",
                flow="ink",
                reason="measured",
                observations=[dict(source="S1", line=1, value=3750, unit="g")],
            ),
        ),
        ("send", dict(to="search", message="check the supplier")),
        ("read", {}),
        ("read", dict(provider_receipt_id=RECEIPT)),
        (
            "map_candidates",
            dict(id="ink", alternatives=[dict(receipt=RECEIPT, reason="ink supplier")]),
        ),
        ("check_access", dict(operation="map_select")),
        (
            "send",
            lambda prior: dict(
                to=prior["contacts"][0], message="ink candidate " + RECEIPT
            ),
        ),
        ("read", {}),
        (
            "map_select",
            dict(
                id="ink",
                receipt=RECEIPT,
                state="matched",
                reason="factory gate, same product",
                boundary="clear",
                fulfillment="not_required",
                basis_quote="printing ink",
            ),
        ),
        ("map_summary", dict(database_status="available")),
        ("deliver", {}),
    ]
    if long_return:
        # The SDK rejects an ungranted operation. The helper may then
        # voluntarily return an existing row with a long comparison attached.
        def note_from_prompt(_prior):
            text = json.dumps(requests[-1]["messages"])
            return {"note_id": re.search(r"note_[0-9a-f]{24}", text)[0]}

        calls[8:9] = [
            ("deliver", {}),
            (
                "send",
                dict(
                    to="editor",
                    message="comparisons " * 420 + "full ending",
                    item_ids=["ink"],
                    receipt_ids=[RECEIPT],
                ),
            ),
            ("shared_read", note_from_prompt),
        ]
    requests = []
    with _loopback(calls, requests) as server:
        endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        atomic_json(
            tmp_path / ".local/credentials/pi-models.json",
            {
                "providers": {
                    "loopback": dict(
                        baseUrl=endpoint,
                        api="openai-completions",
                        apiKey="local",
                        models=[{"id": "fixture"}],
                    )
                }
            },
        )
        atomic_json(
            tmp_path / ".local/model_profiles.json",
            {
                "fixture": dict(
                    provider="loopback",
                    api_type="openai-completions",
                    base_url=endpoint,
                    model_id="fixture",
                )
            },
        )
        plan = Plan(
            workflow="mapping",
            fields={"database": "synthetic"},
            source_ids=["meter"],
            models={role: "fixture" for role in ("editor", "search", "reviewer")},
        )
        plan.token = resolve(tmp_path, job.p, plan)["token"]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            state = job.launch(plan, background=False)
        finally:
            runtime.close()
            server.shutdown()
    logs = job.path / state["id"] / "logs.jsonl"
    events = [json.loads(line) for line in logs.read_bytes().splitlines()]
    results = [e for e in events if e["type"] == "tool_result"]
    assert state["status"] == "committed", (
        state["reason"],
        [e for e in results if not e["ok"]],
    )
    assert [e["agent"] for e in events if e["type"] == "turn"] == [
        "editor",
        "search",
        "editor",
    ]
    assert len(requests) == len(calls)
    assert [e["tool"] for e in results] == [CONTROL + op for op, _ in calls]
    if long_return:
        assert not results[8]["ok"] and results[8]["blocked_contacts"] == ["editor"]
        assert "无权限" in requests[9]["messages"][-1]["content"]
        assert results[9]["result"]["note_id"] == results[10]["result"]["note_id"]
        assert results[10]["result"]["text"].endswith("full ending")
        from scripts.mapping_run_stats import summarize

        stats = summarize(tmp_path, "offline", state["id"])
        for field in (
            "长消息转存数",
            "附引用交接数",
            "未授权工具拦截数",
            "无权查询后同回合转交数",
            "拒权后同回合转交数",
            "共享读取调用数",
        ):
            assert stats[field] == 1, (field, stats)
        assert stats["预算回交数"] == 0
        assert all(e["ok"] for n, e in enumerate(results) if n != 8)
    else:
        assert all(e["ok"] for e in results)
    grant = results[7]["result"]
    assert grant["allowed"] is False and grant["contacts"] == ["editor"]
    assert "无权限" in grant["error"] and grant["code"] == "permission_denied"
    exposed = {tool["function"]["name"] for tool in requests[7]["tools"]}
    assert CONTROL + "map_candidates" in exposed
    assert not exposed.intersection(
        {CONTROL + t for t in ("edit", "map_select", "map_record", "deliver")}
    )
    assert "mcp__calculation__convert" not in exposed
    doc = job.p.version("mapping", "v1")
    (row,) = doc["data"]["items"]
    assert doc["type"] == "mapping@4" and doc["coverage"] == "complete"
    assert row["quantity"] == 3750 and row["unit"] == "g"
    assert any(t["actor"] == "search" and t["ref"] == RECEIPT for t in row["trace"])
    (manifest,) = job.p.history("mapping")
    (entry,) = manifest["accounting"]
    assert (entry["quantity"], entry["unit"]) == (3.75, "kg")
    assert entry["provider_receipt_id"] == RECEIPT
    calc = row["conversion"]["calculation_id"]
    assert list(manifest["calculations"]) == [calc]
    assert manifest["calculations"][calc]["inputs"][0]["ref"] == "meter#L1"
