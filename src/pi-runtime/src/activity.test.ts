import assert from "node:assert/strict";
import test from "node:test";
import { isHandoffTool } from "./activity.js";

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
