import { test } from "node:test";
import assert from "node:assert/strict";
import { appendSoftLimitHint, isNaturalAssistantStop, SettleGuard, settlePolicyOf } from "./settle_guard.js";

const policy = { submit_file: "/x/submit.json", max_nudges: 2, max_turns: 3, timeout_min: 45, max_rejections: 5, model_retry_delays_s: [1, 2] };

test("nudges up to max_nudges then lets it settle without submit", async () => {
  const g = new SettleGuard(policy, () => false);
  g.begin(() => {});
  const r1 = (await g.beforeSettle());
  assert.equal(r1?.continue, true);
  assert.equal(r1?.entries?.[0].type, "custom_message");
  assert.equal((await g.beforeSettle())?.continue, true);
  assert.equal((await g.beforeSettle()), undefined);
  const s = g.summary();
  assert.equal(s.nudges, 2);
  assert.equal(s.submitted, false);
  assert.deepEqual(s.log.map((l) => l.kind), ["nudge", "nudge", "no_submit"]);
  g.clear();
});

test("accepted submit settles without nudge", async () => {
  const g = new SettleGuard(policy, () => true);
  g.begin(() => {});
  assert.equal((await g.beforeSettle()), undefined);
  assert.equal(g.summary().submitted, true);
  g.clear();
});

test("max_turns aborts once and records the reason", async () => {
  let aborted = 0;
  const g = new SettleGuard(policy, () => false);
  g.begin(() => {});
  for (let i = 0; i < 5; i++) g.onTurnEnd(() => (aborted += 1));
  assert.equal(aborted, 1);
  assert.equal(g.summary().abort_reason, "max_turns");
  assert.equal((await g.beforeSettle()), undefined);
  g.clear();
});

test("timeout aborts", async () => {
  let aborted = 0;
  const g = new SettleGuard({ ...policy, timeout_min: 0.0005 }, () => false);
  g.begin(() => (aborted += 1));
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(aborted, 1);
  assert.equal(g.summary().abort_reason, "timeout");
  g.clear();
});

test("policy parsing", async () => {
  assert.equal(settlePolicyOf({}), null);
  assert.equal(settlePolicyOf({ settle: { submit_file: "/a", max_nudges: 1 } })?.max_nudges, 1);
});

test("rejections do not spend nudges; max_rejections fails the turn", async () => {
  let lines = 0;
  const p = { ...policy, rejections_file: "/x/submit_rejections.jsonl", max_rejections: 3 };
  const g = new SettleGuard(p, () => false, () => lines);
  g.begin(() => {});
  lines = 1;
  assert.equal((await g.beforeSettle())?.continue, true); // rejected -> retry reminder
  lines = 2;
  assert.equal((await g.beforeSettle())?.continue, true);
  assert.equal(g.summary().nudges, 0);
  lines = 3;
  let aborted = 0;
  g.onTurnEnd(() => aborted++);
  assert.equal(aborted, 1);
  assert.equal((await g.beforeSettle()), undefined);
  const s = g.summary();
  assert.equal(s.abort_reason, "too_many_rejections");
  assert.equal(s.rejections, 3);
  assert.ok(s.log.some((e) => e.kind === "rejected_retry"));
  g.clear();
});

test("rejections from earlier rounds count toward the node limit", async () => {
  const p = { ...policy, rejections_file: "/x/r.jsonl", max_rejections: 2 };
  const g = new SettleGuard(p, () => false, () => 2);
  g.begin(() => {});
  assert.equal((await g.beforeSettle()), undefined);
  assert.equal(g.summary().abort_reason, "too_many_rejections");
  g.clear();
});

test("max_rejections defaults to 5", async () => {
  assert.equal(settlePolicyOf({ settle: { submit_file: "/s" } })?.max_rejections, 5);
});

test("provider errors retry with waits, no nudge spent, then fail model_error", async () => {
  const waits: number[] = [];
  const g = new SettleGuard({ ...policy, max_turns: 80 }, () => false, () => 0, async (ms) => {
    waits.push(ms);
  });
  g.begin(() => {});
  const err = { stopReason: "error", errorMessage: "Connection error." };
  g.onTurnEnd(() => {}, err);
  assert.equal((await g.beforeSettle())?.continue, true);
  g.onTurnEnd(() => {}, err);
  assert.equal((await g.beforeSettle())?.continue, true);
  g.onTurnEnd(() => {}, err);
  assert.equal(await g.beforeSettle(), undefined);
  const s = g.summary();
  assert.deepEqual(waits, [1000, 2000]);
  assert.equal(s.nudges, 0);
  assert.equal(s.model_errors, 2);
  assert.equal(s.abort_reason, "model_error");
  assert.deepEqual(s.log.map((l) => l.kind), ["model_retry", "model_retry", "abort"]);
  g.clear();
});

test("a good turn after an error goes back to normal nudging", async () => {
  const g = new SettleGuard(policy, () => false, () => 0, async () => {});
  g.begin(() => {});
  g.onTurnEnd(() => {}, { stopReason: "error", errorMessage: "x" });
  await g.beforeSettle();
  g.onTurnEnd(() => {}, { stopReason: "stop" });
  assert.equal((await g.beforeSettle())?.continue, true);
  assert.equal(g.summary().nudges, 1);
  g.clear();
});

test("each log entry is streamed as it happens (I-31)", async () => {
  const seen: string[] = [];
  const g = new SettleGuard({ ...policy, max_turns: 80 }, () => false, () => 0, async () => {
    assert.deepEqual(seen, ["model_retry"]); // streamed before the wait, not at settle
  });
  g.notify = (e) => seen.push(e.kind);
  g.begin(() => {});
  g.onTurnEnd(() => {}, { stopReason: "error", errorMessage: "503" });
  await g.beforeSettle();
  g.clear();
});

test("failed model requests do not count toward max_turns; exhausted retries give a clear Chinese error (Q1, Q14)", async () => {
  const g = new SettleGuard({ ...policy, max_turns: 2, node: "lca-mapping", agent: "executor" }, () => false, () => 0, async () => {});
  let aborted = 0;
  g.begin(() => {});
  const err = { stopReason: "error", errorMessage: "503" };
  g.onTurnEnd(() => aborted++, err);
  await g.beforeSettle();
  g.onTurnEnd(() => aborted++, err);
  await g.beforeSettle();
  assert.equal(g.summary().turns, 0);
  assert.equal(aborted, 0);
  g.onTurnEnd(() => aborted++, err);
  assert.equal(await g.beforeSettle(), undefined);
  const last = g.summary().log.at(-1)!;
  assert.match(last.detail ?? "", /lca-mapping \/ executor 的模型请求重试 2 次后仍失败.*503/);
  g.clear();
});

test("same_tool_limit blocks consecutive identical tool calls", () => {
  const g = new SettleGuard({
    submit_file: "/nope",
    max_nudges: 2,
    max_turns: 30,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [1],
    require_submit: true,
    same_tool_limit: 3,
  });
  g.begin(() => {});
  assert.equal(g.onToolCall("read", { path: "a" }), undefined);
  assert.equal(g.onToolCall("read", { path: "a" }), undefined);
  const soft = g.onToolCall("read", { path: "a" });
  assert.equal(soft?.block, true);
  assert.equal(soft?.phase, "soft");
  assert.match(soft!.reason, /same_tool_limit_soft/);
  assert.equal(g.summary().abort_reason, "");
  const block = g.onToolCall("read", { path: "a" });
  assert.equal(block?.block, true);
  assert.equal(block?.phase, "hard");
  assert.match(block!.reason, /same_tool_limit/);
  assert.equal(g.summary().abort_reason, "same_tool_limit");
});

test("same_tool_limit_soft gives recovery guidance and counts repeated validation failures", () => {
  const g = new SettleGuard({
    submit_file: "/nope",
    max_nudges: 2,
    max_turns: 30,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [1],
    require_submit: true,
    same_tool_limit: 4,
  });
  g.begin(() => {});
  const args = { items: [{ id: "a", factor_ref: "S1#L2" }] };
  assert.equal(g.onToolCall("mcp__schema__edit", args), undefined);
  assert.equal(g.onToolCall("mcp__schema__edit", args), undefined);
  assert.equal(g.onToolCall("mcp__schema__edit", args), undefined);
  const soft = g.onToolCall("mcp__schema__edit", args);
  assert.equal(soft?.block, true);
  assert.equal(soft?.phase, "soft");
  assert.match(soft!.reason, /^same_tool_limit_soft:/);
  assert.match(soft!.reason, /schema\.inspect/);
  assert.match(soft!.reason, /修改参数/);
  assert.equal(g.summary().abort_reason, "");
  const changed = g.onToolCall("mcp__schema__edit", { items: [{ id: "a", ref: "S1#L2" }] });
  assert.equal(changed, undefined);
  assert.equal(g.onToolCall("mcp__schema__edit", args), undefined);

  const v = new SettleGuard({
    submit_file: "/nope",
    max_nudges: 2,
    max_turns: 30,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [1],
    require_submit: true,
    same_tool_limit: 4,
  });
  v.begin(() => {});
  const bad = { factor_analysis: { items: [{ id: "A", factor_ref: "S1#L2" }] } };
  const prior = "items[0].calculation_id 不能为空字符串，不使用该可选参数时请直接省略。";
  for (let i = 0; i < 3; i++) {
    assert.equal(v.noteClientValidation("mcp__schema__edit", bad, undefined, prior), undefined);
  }
  const blocked = v.noteClientValidation("mcp__schema__edit", bad, undefined, prior);
  assert.equal(blocked?.phase, "soft");
  assert.match(blocked!.reason, /^same_tool_limit_soft:/);
  assert.match(blocked!.reason, /上一条报错/);
  assert.match(blocked!.reason, /calculation_id 不能为空字符串/);
  const visible = appendSoftLimitHint(
    [{ role: "toolResult", isError: true, content: [{ type: "text", text: prior }] }],
    blocked!.reason,
  );
  assert.match(String(visible[0]?.content?.[0]?.text), /same_tool_limit_soft/);
  assert.match(String(visible[0]?.content?.[0]?.text), /calculation_id 不能为空字符串/);
  let aborted = 0;
  const hard = v.noteClientValidation("mcp__schema__edit", bad, () => {
    aborted += 1;
  });
  assert.equal(hard?.phase, "hard");
  assert.equal(aborted, 1);
  assert.equal(v.summary().abort_reason, "same_tool_limit");
  v.clear();
  g.clear();
});

test("same_tool_limit resets streak when nested edit args differ", () => {
  const policy = {
    submit_file: "/nope",
    max_nudges: 2,
    max_turns: 30,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [1],
    require_submit: true,
    same_tool_limit: 3,
  };
  const g = new SettleGuard(policy);
  g.begin(() => {});
  const path = "workspace/artifacts/mapping/human_readable_mapping.md";
  const a = { path, edits: [{ oldText: "foo", newText: "bar" }] };
  const b = { path, edits: [{ oldText: "baz", newText: "qux" }] };
  assert.equal(g.onToolCall("edit", a), undefined);
  assert.equal(g.onToolCall("edit", b), undefined);
  assert.equal(g.onToolCall("edit", a), undefined);
  assert.equal(g.onToolCall("edit", a), undefined);
  const block = g.onToolCall("edit", a);
  assert.equal(block?.block, true);
  assert.equal(block?.phase, "soft");
});

test("default assistant aborts on max_turns inclusive (no opt-in)", () => {
  let aborted = 0;
  const g = new SettleGuard(
    {
      submit_file: "/nope",
      max_nudges: 0,
      max_turns: 3,
      timeout_min: 1,
      max_rejections: 5,
      model_retry_delays_s: [],
      require_submit: false,
    },
    () => false,
  );
  g.begin(() => {});
  for (let i = 0; i < 3; i++) g.onTurnEnd(() => (aborted += 1));
  assert.equal(aborted, 1);
  assert.equal(g.summary().abort_reason, "max_turns");
  g.clear();
});

test("natural stopReason whitelist matches Pi SDK stop only", () => {
  assert.equal(isNaturalAssistantStop("stop"), true);
  assert.equal(isNaturalAssistantStop("toolUse"), false);
  assert.equal(isNaturalAssistantStop("length"), false);
  assert.equal(isNaturalAssistantStop("aborted"), false);
  assert.equal(isNaturalAssistantStop(""), false);
  assert.equal(isNaturalAssistantStop(undefined), false);
});

test("max_turns_allow_terminal_turn: budget stop allows end; toolUse at budget aborts", () => {
  let aborted = 0;
  const policy = {
    submit_file: "/nope",
    max_nudges: 0,
    max_turns: 20,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [] as number[],
    require_submit: false,
    max_turns_allow_terminal_turn: true,
  };
  const g = new SettleGuard(policy, () => false);
  g.begin(() => {});
  for (let i = 0; i < 19; i++) {
    g.onTurnEnd(() => (aborted += 1), { stopReason: "toolUse" });
    assert.equal(aborted, 0);
  }
  g.onTurnEnd(() => (aborted += 1), { stopReason: "toolUse" });
  assert.equal(aborted, 1);
  assert.equal(g.summary().abort_reason, "max_turns");
  g.clear();

  let abortedNatural = 0;
  const g2 = new SettleGuard(policy, () => false);
  g2.begin(() => {});
  for (let i = 0; i < 19; i++) g2.onTurnEnd(() => {}, { stopReason: "toolUse" });
  g2.onTurnEnd(() => (abortedNatural += 1), { stopReason: "stop" });
  assert.equal(abortedNatural, 0);
  assert.equal(g2.summary().abort_reason, "");
  g2.onTurnEnd(() => (abortedNatural += 1), { stopReason: "toolUse" });
  assert.equal(abortedNatural, 1);
  assert.equal(g2.summary().abort_reason, "max_turns");
  g2.clear();
});

test("max_turns_allow_terminal_turn: length/missing/unknown at budget abort", () => {
  const policy = {
    submit_file: "/nope",
    max_nudges: 0,
    max_turns: 20,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [] as number[],
    require_submit: false,
    max_turns_allow_terminal_turn: true,
  };
  for (const bad of ["length", "aborted", "weird", ""] as const) {
    let aborted = 0;
    const g = new SettleGuard(policy, () => false);
    g.begin(() => {});
    for (let i = 0; i < 19; i++) g.onTurnEnd(() => {}, { stopReason: "toolUse" });
    g.onTurnEnd(() => (aborted += 1), { stopReason: bad });
    assert.equal(aborted, 1, bad);
    assert.equal(g.summary().abort_reason, "max_turns");
    g.clear();
  }
});

test("max_turns_allow_terminal_turn: provider error at budget does not count turn or fake success", () => {
  let aborted = 0;
  const g = new SettleGuard(
    {
      submit_file: "/nope",
      max_nudges: 0,
      max_turns: 20,
      timeout_min: 1,
      max_rejections: 5,
      model_retry_delays_s: [1],
      require_submit: false,
      max_turns_allow_terminal_turn: true,
    },
    () => false,
  );
  g.begin(() => {});
  for (let i = 0; i < 19; i++) g.onTurnEnd(() => {}, { stopReason: "toolUse" });
  g.onTurnEnd(() => (aborted += 1), { stopReason: "error", errorMessage: "503" });
  assert.equal(aborted, 0);
  assert.equal(g.summary().turns, 19);
  assert.equal(g.summary().abort_reason, "");
  g.clear();
});

test("terminal budget does not open another provider turn", async () => {
  const g = new SettleGuard(
    {
      submit_file: "/nope",
      max_nudges: 2,
      max_turns: 3,
      timeout_min: 1,
      max_rejections: 5,
      model_retry_delays_s: [],
      require_submit: true,
      max_turns_allow_terminal_turn: true,
    },
    () => false,
  );
  g.begin(() => {});
  g.onTurnEnd(() => {}, { stopReason: "stop" });
  g.onTurnEnd(() => {}, { stopReason: "stop" });
  g.onTurnEnd(() => {}, { stopReason: "stop" });
  assert.equal(g.summary().abort_reason, "");
  assert.equal(g.summary().turns, 3);
  assert.equal(await g.beforeSettle(), undefined);
  assert.equal(g.summary().turns, 3);
  g.clear();
});

test("a new guard starts at zero after a previous dispatch spent its budget", () => {
  const policy = {
    submit_file: "/nope",
    max_nudges: 0,
    max_turns: 100,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [] as number[],
    require_submit: false,
    max_turns_allow_terminal_turn: true,
  };
  const spent = new SettleGuard(policy, () => false);
  spent.begin(() => {});
  spent.onTurnEnd(() => {}, { stopReason: "stop" });
  const fresh = new SettleGuard(policy, () => false);
  assert.equal(spent.summary().turns, 1);
  assert.equal(fresh.summary().turns, 0);
  assert.equal(fresh.summary().abort_reason, "");
  spent.clear();
});

test("legacy require_submit false still nudges toward submit", async () => {
  const g = new SettleGuard({
    submit_file: "/nope",
    max_nudges: 2,
    max_turns: 30,
    timeout_min: 1,
    max_rejections: 5,
    model_retry_delays_s: [1],
    require_submit: false,
    same_tool_limit: 0,
  });
  g.begin(() => {});
  const out = await g.beforeSettle();
  assert.ok(out?.continue);
});

test("handoff abort is requested once, independent of tool name/summary; next segment resets", () => {
  let exists = false;
  let aborts = 0;
  const g = new SettleGuard(policy, () => exists);
  g.begin(() => {});
  g.onToolResult(() => aborts++);
  assert.equal(aborts, 0);
  exists = true;
  g.onToolResult(() => aborts++);
  assert.equal(g.onToolCall("read", {}, () => aborts++)?.block, true);
  g.onToolResult(() => aborts++);
  assert.equal(aborts, 1);
  assert.equal(g.summary().abort_reason, "");
  exists = false;
  g.begin(() => {});
  assert.equal(g.onToolCall("mcp__harness_control__deliver", { summary: "new segment" }), undefined);
  exists = true;
  g.onToolResult(() => aborts++);
  assert.equal(aborts, 2);
  g.clear();
});

test("LCA role reminder never assigns repair work or grants delivery", async () => {
  let lines = 0;
  const g = new SettleGuard({
    ...policy,
    nudge_text: "请仅使用 send 或 pause。",
    rejections_file: "/x/rejections",
  }, () => false, () => lines);
  g.begin(() => {});
  lines++;
  const reject = await g.beforeSettle();
  assert.equal(reject?.continue, true);
  assert.doesNotMatch(reject?.entries?.[0].content, /编排者|deliver|派遣/);
  assert.equal((await g.beforeSettle())?.entries?.[0].content, "请仅使用 send 或 pause。");
  g.clear();
});
