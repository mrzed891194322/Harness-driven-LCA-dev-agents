import assert from "node:assert/strict";
import test from "node:test";
import {
  activePlan, allSourceIds, draftKey, initialPlan, inputChoices, planNodes,
  type Catalog, type Workflow,
} from "./workspace.ts";

const flow: Workflow = {
  id: "study", target: "study", output: "foreground", title: "Study", description: "",
  inventory: false, prepare: "normalize", nodes: ["normalize", "study"],
  fields: [{ id: "scope", label: "Scope", required: false, placeholder: "" }],
};
const catalog: Catalog = {
  projects: [], schemas: [], workflows: [flow], tools: [], origins: {},
  nodes: flow.nodes.map(id => ({
    id, title: id, delivery: { by: "editor" },
    agents: { editor: { write: ["foreground"], tools: [], contacts: [] } },
  })),
};

test("a workflow, mode, project or baseline change gets a separate draft", () => {
  const keys = [
    draftKey("p", "w", "new"), draftKey("p", "w", "revise"),
    draftKey("p", "w", "revise", "v1"), draftKey("p", "w", "revise", "v2"),
    draftKey("p2", "w", "new"), draftKey("p", "x", "new"),
  ];
  assert.equal(new Set(keys).size, keys.length);
});

test("purpose selects the conversion node regardless of sources or count", () => {
  const plan = initialPlan(flow, "new", "", { source_ids: ["paste", "table.csv", "report.pdf"] });
  assert.deepEqual(planNodes(catalog, flow, plan).map(n => n.id), ["study"]);
  plan.input_kind = "external";
  assert.deepEqual(planNodes(catalog, flow, plan).map(n => n.id), ["normalize", "study"]);
  plan.source_ids = ["evidence"];
  assert.deepEqual(planNodes(catalog, flow, plan).map(n => n.id), ["normalize", "study"]);
});

test("role overrides and fields outside the selected route never reach the request", () => {
  const plan = initialPlan(flow, "new", "", {
    fields: { scope: "one product", old: "unused" }, inventory: "old",
    prompts: { "normalize.editor": "prepare", "study.editor": "review" },
  });
  const request = activePlan(plan, flow, planNodes(catalog, flow, plan));
  assert.deepEqual(request.fields, { scope: "one product" });
  assert.deepEqual(request.prompts, { "study.editor": "review" });
  assert.equal(request.inventory, undefined);
});

test("evidence stays attached to a chosen baseline, conversion starts from external data", () => {
  assert.deepEqual(inputChoices(flow, "revise", "v1"), ["standard"]);
  assert.deepEqual(inputChoices(flow, "revise"), ["external"]);
  assert.deepEqual(inputChoices({ ...flow, inventory: true }, "revise", "v2"), ["standard", "external"]);
});

test("all uploaded files are inputs while preserving the primary inventory", () => {
  const files = [
    { id: "paper", name: "paper.pdf", size: 1, note: "" },
    { id: "inventory", name: "inventory.json", size: 1, note: "existing" },
    { id: "table", name: "table.csv", size: 1, note: "" },
  ];
  assert.deepEqual(allSourceIds(files, []), ["paper", "inventory", "table"]);
  assert.deepEqual(allSourceIds(files, [], true), ["inventory", "paper", "table"]);
  assert.deepEqual(allSourceIds(files, ["table", "missing"], true), ["table", "paper", "inventory"]);
  assert.deepEqual(allSourceIds(files, ["inventory"], true), ["inventory", "paper", "table"]);
  assert.deepEqual(allSourceIds([], ["missing"]), []);
});
