import { test } from "node:test";
import assert from "node:assert/strict";
import { parseJsonPreview, resolveResultHref, resultRow, summarizeJson } from "./result-preview.ts";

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

test("a pending direct mapping preserves the known amount and location without adopting a candidate", () => {
  const row = resultRow({
    flow: "用电量", quantity: 120, unit: "kWh", state: "pending", reason: "缺少用电地区",
    candidates: [{ id: "id-1", name: "候选电网" }],
    trace: [
      { origin: "source", ref: "s-1#月报!B2" },
      { origin: "tool", ref: "tools#search" },
      { origin: "source", ref: "s-1#月报!B2" },
    ],
  });
  assert.deepEqual(row, {
    flow: "用电量", amount: "120 kWh", state: "pending", reason: "缺少用电地区",
    provider: "", selected: "", refs: ["s-1#月报!B2"],
  });
});

test("mapping results keep the quantity alongside a selected provider and retain legacy inventory references", () => {
  const matched = {
    inventory_id: "A02", state: "matched", selected: "id-2",
    candidates: [{ id: "id-1", name: "other" }, { id: "id-2", name: "adopted" }],
  };
  const row = resultRow({ ...matched, flow: "Input", quantity: 0, unit: "kg", trace: [{ origin: "inventory", ref: "A02" }] });
  assert.equal(row.provider, "adopted");
  assert.equal(row.amount, "0 kg");
  assert.deepEqual(row.refs, ["A02"]);
  assert.equal(resultRow(matched).flow, "A02");
  assert.equal(resultRow(matched).selected, "id-2");
  assert.equal(resultRow({ quantity: null, unit: "kg" }).amount, "— kg");
  assert.equal(resultRow(null).amount, "—");
});
