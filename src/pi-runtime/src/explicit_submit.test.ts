import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { SettleGuard } from "./settle_guard.js";

test("settle policy always nudges when submit missing", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "explicit-submit-"));
  const file = path.join(dir, "submit.json");
  const guard = new SettleGuard({
    submit_file: file,
    max_nudges: 2,
    max_turns: 100,
    timeout_min: 0,
    max_rejections: 5,
    model_retry_delays_s: [],
    require_submit: false,
  });
  const result = await guard.beforeSettle();
  assert.ok(result?.continue);
  assert.match(String(result?.entries?.[0]?.content ?? ""), /submit/);
  fs.rmSync(dir, { recursive: true, force: true });
});