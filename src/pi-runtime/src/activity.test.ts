import assert from "node:assert/strict";
import test from "node:test";
import { isHandoffTool } from "./activity.js";

test("the v5 submit tool is the handoff", () => {
  assert.ok(isHandoffTool("submit"));
  assert.ok(isHandoffTool("mcp__custom_ext__submit"));
  assert.ok(isHandoffTool("mcp__harness_work__submit"));
  assert.ok(!isHandoffTool("submit_handoff"));
  assert.ok(!isHandoffTool("resubmit_draft"));
});
