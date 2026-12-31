import assert from "node:assert/strict";
import test from "node:test";
import { ActivityRelay, type ActivityEvent, isHandoffTool, modelDiagnostic } from "./activity.js";
import { redact } from "./injection.js";

test("harness_control send / deliver are the handoff (v6 D20)", () => {
  assert.ok(isHandoffTool("send"));
  assert.ok(isHandoffTool("deliver"));
  assert.ok(isHandoffTool("mcp__harness_control__send"));
  assert.ok(isHandoffTool("mcp__harness_control__deliver"));
  assert.ok(!isHandoffTool("mcp__harness_control__node_status"));
  assert.ok(!isHandoffTool("mcp__lca_harness__submit"));
  assert.ok(!isHandoffTool("send_draft"));
  assert.ok(!isHandoffTool("resend_x"));
});

test("audit tool pairs retain unabridged structured evidence but exclude binary and private data", () => {
  const events: ActivityEvent[] = [];
  const relay = new ActivityRelay("lca", e => events.push(redact(e, ["secret-value"])), true);
  const tool = { toolCallId: "call_1", toolName: "mcp__harness_control__edit" };
  const evidence = "陈述".repeat(400);
  relay.handle({ type: "message_update", assistantMessageEvent: { type: "thinking_delta", delta: "private-thought" } });
  relay.handle({ ...tool, type: "tool_execution_start", args: {
    changes: [{ value: evidence }], api_key: "sensitive-key", comment: "secret-value",
  } });
  relay.handle({ ...tool, type: "tool_execution_end", result: {
    details: { debug: "private-details" },
    content: [
      { type: "text", text: JSON.stringify({ note: evidence, password: "private-pass" }) },
      { type: "image", data: "private-bytes" },
    ],
  }, durationMs: 25, isError: true });
  assert.equal(events.length, 2);
  assert.deepEqual(events[0].args?.changes, [{ value: evidence }]);
  assert.equal(events[1].tool_call_id, events[0].tool_call_id);
  assert.equal(events[1].duration_ms, 25);
  assert.equal(events[1].is_error, true);
  assert.deepEqual(events[1].result, [
    { note: evidence, password: "[REDACTED]" }, { type: "image", omitted: true },
  ]);
  assert.doesNotMatch(JSON.stringify(events), /private-|sensitive-key|secret-value/);
});

test("schema failures give one fixed response without echoing the patch", () => {
  const events: ActivityEvent[] = [];
  const relay = new ActivityRelay("lca", event => events.push(event), true);
  const text = 'Validation failed for tool "mcp__harness_control__edit":\n  - changes.3.value2: unknown field\n\nReceived arguments:\n' + "private-data".repeat(6000);
  relay.handle({ type: "tool_execution_end", toolName: "mcp__harness_control__edit",
    toolCallId: "call_2", result: { content: [{ type: "text", text }] }, isError: true });
  assert.equal(modelDiagnostic(text), "changes.3.value2 参数不符合工具定义。");
  assert.deepEqual(events[0].result, {
    ok: false, code: "invalid_arguments", error: "changes.3.value2 参数不符合工具定义。",
  });
  assert.doesNotMatch(JSON.stringify(events), /private-data/);
});

test("short corrections and permission refusals stay distinct", () => {
  assert.ok(isHandoffTool("mcp__workflow__deliver"));
  const missing = "Validation failed for tool edit:\n  - items.0: must have required property 'unit'\n\nReceived arguments:\nprivate";
  assert.equal(modelDiagnostic(missing), "请补填 items[0].unit。");
  assert.equal(modelDiagnostic(missing.replace("items.0", "rows.2").replace("unit", "reason")), "请补填 rows[2].reason。");
  assert.equal(modelDiagnostic(JSON.stringify({error:"数量未核实。",tips:"请核对 ref。"})), "数量未核实。 请核对 ref。");
  assert.equal(modelDiagnostic(JSON.stringify({error:"hidden",code:"permission_denied",tips:"hidden"})), "当前角色无权限。");
});
