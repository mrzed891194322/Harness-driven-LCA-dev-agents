import { test } from "node:test";
import assert from "node:assert/strict";
import { parseJsonPreview, resolveResultHref, summarizeJson } from "./result-preview.ts";

test("resolveResultHref joins relative paths under the current file", () => {
  assert.equal(
    resolveResultHref("workspace/artifacts/foreground/foreground.md", "foreground.json"),
    "workspace/artifacts/foreground/foreground.json",
  );
  assert.equal(
    resolveResultHref("workspace/artifacts/foreground/foreground.md", "../mapping/mapping.json"),
    "workspace/artifacts/mapping/mapping.json",
  );
  assert.equal(
    resolveResultHref("workspace/artifacts/foreground/foreground.md", "workspace/artifacts/report/report.md"),
    "workspace/artifacts/report/report.md",
  );
  assert.equal(resolveResultHref("workspace/artifacts/foreground/foreground.md", "https://example.com/a.md"), null);
  assert.equal(resolveResultHref("workspace/artifacts/foreground/foreground.md", "#section"), null);
});

test("summarizeJson and parseJsonPreview cover common shapes", () => {
  assert.deepEqual(summarizeJson({ a: 1, b: 2 }), { kind: "object", keys: 2 });
  assert.deepEqual(summarizeJson([1, 2, 3]), { kind: "array", length: 3 });
  assert.deepEqual(summarizeJson("x"), { kind: "scalar", type: "string" });
  assert.deepEqual(summarizeJson(null), { kind: "scalar", type: "null" });

  assert.equal(parseJsonPreview('{"ok":true}').ok, true);
  assert.equal(parseJsonPreview("{bad").ok, false);
});
