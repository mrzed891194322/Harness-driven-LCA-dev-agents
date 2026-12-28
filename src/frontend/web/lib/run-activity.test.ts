import assert from "node:assert/strict";
import test from "node:test";
import { activityRows, previewActivity, toolName, type Activity } from "./run-activity.ts";
import type { Run } from "./workspace.ts";

const event = (seq: number, type: string, fields: Partial<Activity> = {}): Activity => ({
  seq, type, time: "2026-12-28T09:00:00Z", ...fields,
});

test("activity stays chronological and separates repeated turns of the same agent", () => {
  const editor = { node: "foreground", agent: "editor", turn_id: "a" };
  const rows = activityRows([
    event(1, "node", { node: "foreground" }),
    event(2, "turn", editor),
    event(3, "tool", editor),
    event(4, "send", { ...editor, to: "reviewer" }),
    event(5, "turn", { ...editor, turn_id: "b" }),
    event(6, "tool", { ...editor, turn_id: "b" }),
    event(7, "node", { node: "mapping" }),
  ]);
  assert.deepEqual(rows.map(row => row.kind), ["event", "turn", "event", "event", "turn", "event", "event"]);
  assert.deepEqual(rows.map(row => row.item.seq), [1, 2, 3, 4, 5, 6, 7]);
});

test("a truncated window retains its preceding turn", () => {
  const turn = event(1, "turn", { node: "foreground", agent: "editor", turn_id: "a", model: "test" });
  const rows = activityRows([event(5, "tool", { node: "foreground", agent: "editor", turn_id: "a" })], turn);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].item.model, "test");
});

test("legacy preview events are grouped without claiming tool success", () => {
  const run = {
    events: [
      event(1, "turn", { node: "foreground", agent: "editor", turn_id: "a" }),
      event(2, "tool", { node: "foreground", agent: "editor", tool: "mcp__harness_control__read" }),
    ],
  } as unknown as Run;
  const rows = activityRows(previewActivity(run));
  assert.equal(rows.length, 2);
  assert.equal(rows[1].item.state, "unknown");
  assert.equal(toolName(rows[1].item.tool), "harness_control.read");
});
