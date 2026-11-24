import assert from "node:assert/strict";
import test from "node:test";

import { stableToolInputFingerprint } from "./tool_call_fingerprint.js";

test("stable fingerprint sorts object keys recursively", () => {
  const a = { b: 1, a: { y: 2, x: 3 } };
  const b = { a: { x: 3, y: 2 }, b: 1 };
  assert.equal(stableToolInputFingerprint(a), stableToolInputFingerprint(b));
});

test("stable fingerprint keeps array order and distinguishes types", () => {
  const edits = [{ old_string: "a", new_string: "b" }, { old_string: "c", new_string: "d" }];
  const reordered = [{ old_string: "c", new_string: "d" }, { old_string: "a", new_string: "b" }];
  assert.notEqual(stableToolInputFingerprint(edits), stableToolInputFingerprint(reordered));
  assert.notEqual(stableToolInputFingerprint(1), stableToolInputFingerprint("1"));
});