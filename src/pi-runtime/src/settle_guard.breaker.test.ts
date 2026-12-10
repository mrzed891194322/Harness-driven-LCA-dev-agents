import assert from "node:assert/strict";
import test from "node:test";

import { SettleGuard } from "./settle_guard.js";

const policy = {
  submit_file: "/tmp/submit.json",
  max_nudges: 2,
  max_turns: 30,
  timeout_min: 1,
  max_rejections: 5,
  model_retry_delays_s: [1],
  require_submit: true,
  same_tool_limit: 3,
};

for (const submitTool of ["mcp__harness_control__deliver", "mcp__harness_control__send"]) {
  test(`${submitTool} clears same-tool streak`, () => {
    const g = new SettleGuard(policy);
    g.begin(() => {});
    const args = { path: "workspace/x", edits: [{ oldText: "a", newText: "b" }] };
    assert.equal(g.onToolCall("edit", args), undefined);
    assert.equal(g.onToolCall("edit", args), undefined);
    assert.equal(g.onToolCall("edit", args)?.phase, "soft");
    assert.equal(g.onToolCall(submitTool, { status: "done", summary: "ok" }), undefined);
    assert.equal(g.onToolCall("edit", args), undefined);
  });
}

test("different args reset streak before soft limit", () => {
  const g = new SettleGuard(policy);
  g.begin(() => {});
  const a = { path: "p", edits: [{ oldText: "1", newText: "2" }] };
  const b = { path: "p", edits: [{ oldText: "3", newText: "4" }] };
  assert.equal(g.onToolCall("edit", a), undefined);
  assert.equal(g.onToolCall("edit", b), undefined);
  assert.equal(g.onToolCall("edit", a), undefined);
  assert.equal(g.onToolCall("edit", a), undefined);
  assert.equal(g.onToolCall("edit", a)?.phase, "soft");
});