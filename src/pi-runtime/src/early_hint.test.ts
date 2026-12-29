import { test } from "node:test";
import assert from "node:assert/strict";
import { SettleGuard, settlePolicyOf } from "./settle_guard.js";

const policy = settlePolicyOf({ settle: {
  submit_file: "disabled", max_turns: 10, timeout_min: 0, budget_hint: "可用 send 交接。",
} })!;

test("warn once after three unsuccessful tools and once near the end, without forcing a handoff", () => {
  const guard = new SettleGuard(policy, () => false);
  guard.begin(() => {});
  const turn = (isError: boolean) => {
    guard.onTurnEnd(() => {}, { stopReason: "toolUse" });
    return guard.earlyHint([{ isError }]);
  };
  assert.equal(turn(true), undefined);
  assert.equal(turn(false), undefined);
  assert.equal(turn(true), undefined);
  assert.equal(turn(true), undefined);
  assert.match(turn(true)!, /连续.*5 次.*send/);
  assert.equal(turn(true), undefined);
  assert.equal(turn(false), undefined);
  assert.match(turn(false)!, /2 次.*send/);
  assert.equal(turn(false), undefined);
  assert.equal(guard.summary().nudges, 0);
  assert.equal(guard.summary().abort_reason, "");
  assert.deepEqual(guard.summary().log.map(e => e.detail), ["tool_errors", "low_budget"]);
  assert.equal(turn(false), undefined);
  assert.equal(guard.summary().abort_reason, "max_turns");
  guard.begin(() => {});
  assert.equal(turn(true), undefined);
  assert.equal(turn(true), undefined);
  assert.match(turn(true)!, /连续/);
});

test("hints are opt-in and suppressed for accepted actions or empty batches", () => {
  const batch = Array(3).fill({ isError: true });
  assert.equal(new SettleGuard({ ...policy, budget_hint: undefined }, () => false).earlyHint(batch), undefined);
  assert.equal(new SettleGuard(policy, () => true).earlyHint(batch), undefined);
  assert.equal(new SettleGuard(policy, () => false).earlyHint([]), undefined);
});
