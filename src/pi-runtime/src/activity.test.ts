import assert from "node:assert/strict";
import test from "node:test";
import { ActivityRelay, type ActivityEvent, isHandoffTool } from "./activity.js";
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
