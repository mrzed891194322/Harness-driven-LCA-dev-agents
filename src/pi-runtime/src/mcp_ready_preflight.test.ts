import { test } from "node:test";
import assert from "node:assert/strict";
import { mcpReadyPreflight } from "./session_host.js";

test("mcpReadyPreflight skips when no settle", () => {
  assert.equal(mcpReadyPreflight(["read"], {}), null);
});

test("mcpReadyPreflight requires handoff tool when settle present", () => {
  const ctx = { settle: { submit_file: "/tmp/submit.json", max_nudges: 1 } };
  assert.equal(mcpReadyPreflight(["read", "write"], ctx), "missing handoff send/deliver tool");
  assert.equal(mcpReadyPreflight(["mcp__harness_control__send"], ctx), null);
});