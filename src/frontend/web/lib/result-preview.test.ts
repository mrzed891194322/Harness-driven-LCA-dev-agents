import { test } from "node:test";
import assert from "node:assert/strict";
import { calculationCounts, itemDiffs, mappingPreview, metricSummary, modelPreview, parentItems, reviewCoverage, parseJsonPreview, resolveResultHref, resultRow, resultTables, summarizeJson } from "./result-preview.ts";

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

const provider_receipt_id = "provider_0123456789abcdef01234567";
const accountingEntry = {
  id: "I", process_id: "P", flow_id: "F", quantity: 3, unit: "kg", provider_receipt_id,
};
const committed = { accounting: [accountingEntry] };
const adoption = {
  status: "ready", basis: "converted", basis_reason: "质量换算", basis_quote: "Reference mass",
  boundary: "clear", boundary_reason: "厂门交接", transport_review: "distinct", provider_receipt_id,
};
const mapped = {
  id: "I", state: "proxy", flow: "Material", selected: "P",
  quantity: 3000, unit: "g", candidates: [{ id: "P", flow_id: "F", unit: "kg" }],
  conversion: { quantity: 3, unit: "kg", formula: "q / 1000", calculation_id: "calc_123" },
  trace: [{ calculation_id: "calc_123" }, { calculation_id: "calc_other" }],
  adoption,
};
const mapping = {
  type: "mapping@3", data: { items: [mapped] },
  reference_flow: { name: "Product", quantity: 2, unit: "pcs", ref: "s#batch" },
};

test("eligibility uses the committed accounting entries and keeps source amounts distinct", () => {
  const view = mappingPreview(mapping, committed);
  assert.ok(view && !view.legacy);
  assert.equal(view.ready, 1);
  assert.equal(view.held, 0);
  assert.deepEqual(view.reference, { name: "Product", amount: "2 pcs", ref: "s#batch" });
  assert.equal(resultRow(mapped).amount, "3000 g");
  assert.equal(view.rows[0].includedAmount, "3 kg");
  assert.equal(view.rows[0].providerReceipt, provider_receipt_id);
  assert.deepEqual(view.rows[0].calculationReceipts, ["calc_123", "calc_other"]);
  assert.equal(view.rows[0].basisReason, "质量换算");
  assert.equal(view.rows[0].basisQuote, "Reference mass");
  assert.equal(view.rows[0].boundaryReason, "厂门交接");
  const same = {
    ...mapped, quantity: 0, unit: "kg", state: "matched",
    conversion: undefined, adoption: { ...adoption, basis: "same" },
  };
  const zero = mappingPreview({ ...mapping, data: { items: [same] } }, { accounting: [{ ...accountingEntry, quantity: 0 }] });
  assert.ok(zero && !zero.legacy);
  assert.equal(zero.rows[0].includedAmount, "0 kg");
});

test("selected providers on held, excluded, pending, incomplete and draft rows never supply a usable amount", () => {
  for (const change of [
    { adoption: { ...adoption, status: "held" } },
    { adoption: { ...adoption, boundary: "overlap" } },
    { adoption: { ...adoption, transport_review: "unresolved" } },
    { adoption: { ...adoption, basis: "unknown" } },
    { adoption: { ...adoption, basis_quote: "" } },
    { candidates: [{ id: "P", flow_id: "F", unit: "g" }] },
    { adoption: undefined }, { conversion: null },
    { conversion: { ...mapped.conversion, calculation_id: "" } },
    ...["pending", "excluded", "unmatched", "unknown"].map(state => ({ state })),
  ]) {
    const preview = mappingPreview({ ...mapping, data: { items: [{ ...mapped, ...change }] } }, committed);
    assert.ok(preview && !preview.legacy);
    assert.equal(preview.ready, 0);
    assert.equal(preview.rows[0].includedAmount, "");
  }
  const draft = mappingPreview(mapping);
  assert.ok(draft && !draft.legacy);
  assert.equal(draft.rows[0].status, "draft");
  assert.equal(draft.rows[0].includedAmount, "");
});

test("missing, duplicated or inconsistent accounting entries cannot confirm a mapping", () => {
  for (const accounting of [
    undefined, [], [accountingEntry, accountingEntry],
    ...Object.keys(accountingEntry).map(key => [{ ...accountingEntry, [key]: "other" }]),
  ]) {
    const view = mappingPreview(mapping, { accounting });
    assert.ok(view && !view.legacy);
    assert.equal(view.rows[0].status, "unconfirmed");
    assert.equal(view.rows[0].includedAmount, "");
  }
});

test("legacy mappings remain read-only and independent custom schemas keep their generic preview", () => {
  for (const type of ["mapping@1", "mapping@2"]) {
    assert.deepEqual(mappingPreview({ ...mapping, type }, committed), { type, legacy: true });
  }
  assert.equal(mappingPreview({ ...mapping, type: "custom@3" }, committed), null);
  const empty = mappingPreview({ type: "mapping@3", coverage: "no_data" }, { accounting: [] });
  assert.ok(empty && !empty.legacy);
  assert.equal(empty.ready, 0);
  assert.deepEqual(empty.rows, []);
});

test("v4 eligibility checks fulfillment independently from duplicate coverage", () => {
  for (const [fulfillment, quote, expected] of [
    ["included", "on-site sorting included", 1], ["included", "", 0], ["missing", "", 0],
    ["unknown", "", 0], ["separate", "", 0], ["not_required", "", 1],
  ] as const) {
    const item = { ...mapped, adoption: { ...adoption, fulfillment, scope_quote: quote } };
    const v = mappingPreview({ type: "mapping@4", data: { items: [item] } }, committed);
    assert.ok(v && !v.legacy);
    assert.equal(v.ready, expected);
    assert.equal(v.rows[0].fulfillment, fulfillment);
    assert.equal(v.rows[0].scopeQuote, quote);
  }
});

test("model accounting, process exchange readback and baseline receipts are distinct", () => {
  const row = { ...mapped, process: "mix", adoption: { ...adoption, fulfillment: "not_required" } };
  const exchange = { id: row.id, process_id: "X", exchange_id: 2, quantity: 3, unit: "kg" };
  const product_system = {
    product_system_id: "system", graph: { status: "success" }, exchanges: [exchange],
    process_ids: { mix: "X", polish: "Y" },
  };
  const solver = { product_system_id: "system", system_receipt_id: "S" };
  const model = { type: "model@1", data: { items: [row] }, product_system, solver };
  const decisions = mappingPreview(model, committed);
  assert.ok(decisions && !decisions.legacy);
  assert.equal(decisions.ready, 1);
  assert.equal(modelPreview(mapping, {}), null);
  assert.equal(modelPreview(model)?.built, false);
  assert.equal(modelPreview(model, { ...committed, systems: {} })?.built, false);

  const build = { status: "verified", system_receipt_id: "S", product_system };
  assert.equal(modelPreview(model, { build: { ...build, status: "pending" } })?.built, false);
  const wrongModel = { ...build, product_system: { product_system_id: "other" } };
  assert.equal(modelPreview(model, { build: wrongModel })?.built, false);
  const readback = modelPreview(model, { build });
  assert.ok(readback?.built);
  assert.equal(readback.processes, 2);
  assert.equal(readback.solved, false);
  assert.equal(readback.readback(row)?.amount, "3 kg");
  assert.equal(readback.readback({ ...row, process: "polish" }), null);
  const duplicate = { ...product_system, exchanges: [exchange, exchange] };
  assert.equal(modelPreview({ ...model, product_system: duplicate }, { build })?.readback(row), null);
  const receipt = { ...solver, operation: "solve_system", ok: true };
  const solved = modelPreview(model, { build, systems: { S: receipt } });
  assert.ok(solved?.solved);
  assert.equal(solved.receiptId, "S");
  const wrongBuild = { ...build, system_receipt_id: "unrelated" };
  assert.equal(modelPreview(model, { build: wrongBuild, systems: { S: receipt } })?.solved, false);
  const other = { ...receipt, product_system_id: "unrelated" };
  assert.equal(modelPreview(model, { build, systems: { S: other } })?.solved, false);
});

test("independent result arrays retain zero and negative values and do not require data.items", () => {
  const data = {
    contributions: [{ id: "f", amount: { quantity: 0, unit: "kg" }, share_pct: null }],
    scenarios: [{ id: "s", delta: { quantity: -1.25, unit: "kg" } }, { id: "other" }],
    custom: [{ key: "id", value: false }], gaps: ["unresolved"], empty: [],
  };
  const tables = resultTables(data, 1);
  assert.deepEqual(tables.map(t => t.key), ["contributions", "scenarios", "custom"]);
  assert.deepEqual(tables[0].rows[0], ["f", "0 kg", "—"]);
  assert.equal(tables[1].total, 2);
  assert.deepEqual(tables[1].rows[0], ["s", "-1.25 kg"]);
  assert.equal(tables[2].rows[0][1], "false");
});

test("coverage counts even disputed final reviews without calling them approval", () => {
  const r = reviewCoverage([{ revision: 7, same_revision: false, verdict: "checked" },
    { revision: 8, same_revision: true, verdict: "disputed", scope: "items", item_ids: ["F1"] }]);
  assert.equal(r.same, 1);
  assert.equal(r.entries[1].verdict, "disputed");
  assert.deepEqual(r.entries[1].items, ["F1"]);
  assert.equal(reviewCoverage(undefined).entries.length, 0);
  assert.equal(reviewCoverage([{ same_revision: "true" }]).same, 0);
});

test("show a submitted reason only when earlier reviews do not cover the final draft", () => {
  const old = { revision: 4, same_revision: false };
  assert.equal(reviewCoverage([old], "  only wording changed ").unreviewedReason, "only wording changed");
  assert.equal(reviewCoverage([old]).unreviewedReason, "");
  assert.equal(reviewCoverage([old], { note: "malformed" }).unreviewedReason, "");
  assert.equal(reviewCoverage([], "unused").unreviewedReason, "");
  assert.equal(reviewCoverage([old, { same_revision: true }], "unused").unreviewedReason, "");
});

test("archived, supporting and unresolved receipt counts remain separate", () => {
  assert.deepEqual(calculationCounts({ calculations: { a: {} }, supporting_calculations: { b: {}, c: {} },
    unresolved_calculations: { d: "unavailable" } }), { adopted: 1, supporting: 2, unresolved: 1 });
  assert.deepEqual(calculationCounts({ calculations: { a: {} } }), { adopted: 1, supporting: 0, unresolved: 0 });
  assert.deepEqual(calculationCounts({ calculations: null, supporting_calculations: [1], unresolved_calculations: "bad" }),
    { adopted: 0, supporting: 0, unresolved: 0 });
});

test("parent items and version diffs stay keyed by stable item IDs", () => {
  const parent = { data: { items: [
    { id: "I17", flow: "污泥", quantity: 20, unit: "kg", trace: [{ ref: "s1#L1" }] },
    { id: "T1", flow: "运输", quantity: 3, unit: "tkm", trace: [{ ref: "s1#L2" }] },
  ] } };
  const current = { data: { items: [
    { id: "I17", flow: "污泥", quantity: 21, unit: "kg", trace: [{ ref: "s2#L1" }] },
    { id: "T1", flow: "运输", quantity: 3, unit: "tkm", trace: [{ ref: "s1#L2" }] },
    { id: "N1", flow: "新行", quantity: 1, unit: "kg", trace: [] },
  ] } };
  assert.deepEqual(parentItems(parent).map(row => row.item_id), ["I17", "T1"]);
  assert.deepEqual(itemDiffs(parent, current), [
    { item_id: "I17", label: "污泥", kind: "changed", before: "20 kg", after: "21 kg", refs: "s2#L1" },
    { item_id: "N1", label: "新行", kind: "added", before: "—", after: "1 kg", refs: "—" },
  ]);
});

test("covered subtotal cannot masquerade as full metric, including zero", () => {
  const v = { quantity: 0, unit: "kg" };
  const result = metricSummary({ metric: { label: "X", subtotal: v, subtotal_scope: { excluded: ["power"] } } });
  assert.deepEqual(result, { label: "X", amount: "0 kg", subtotal: true, missing: ["power"], remainder: "" });
  assert.equal(metricSummary({ metric: { total: v, subtotal: v } }), null);
  assert.equal(metricSummary({ metric: { total: v, unallocated: v } })?.remainder, "0 kg");
  assert.equal(metricSummary({}), null);
});

test("the selected source and alternatives stay visible even when readings agree", () => {
  const study = (selected: string | null) => ({ data: { items: [
    { id: "water", quantity: 0, unit: "kg", selection: { by: "user", selected, reason: "measured" },
      trace: [{ evidence_id: "E1", ref: "file#L1", raw: { value: 0, unit: "kg" } },
              { evidence_id: "E2", ref: "file#L2", raw: { value: 0, unit: "kg" } }] }
  ] } });
  const row = parentItems(study("E1"))[0];
  assert.equal(row.choices[1].amount, "0 kg");
  assert.equal(row.choices[1].ref, "file#L2");
  assert.equal(row.selected, "E1");
  assert.equal(row.by, "user");
  assert.equal(parentItems(study(null))[0].selected, "");
  assert.equal(itemDiffs(study("E1"), study("E2"))[0].after, "0 kg · E2");
});
