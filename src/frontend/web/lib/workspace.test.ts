import assert from "node:assert/strict";
import test from "node:test";
import {
  activePlan, agentOperations, draftKey, hasStandardInput, initialPlan, inputChoices, planNodes, plansForNode, planTitle,
  restorePlan, selectedSourceIds, REVISION_LOCKED,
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

test("node cards keep all matching personal plans and their original IDs", () => {
  const alias = { ...flow, id: "my-study" };
  const data = { ...catalog, workflows: [flow, alias, { ...flow, id: "x", target: "other" }] };
  const plans = plansForNode(data, "study");
  assert.deepEqual(plans.map(plan => plan.id), ["study", "my-study"]);
  assert.deepEqual(plans.map(planTitle), ["Study", "Study · my-study"]);
  assert.deepEqual(plansForNode(data, "normalize"), []);
  assert.equal(initialPlan(plans[1], "new", "").workflow, "my-study");
  assert.deepEqual(planNodes(data, plans[1]).map(node => node.id), ["study"]);
});

test("agent operations reflect mounted controls and the final preview without write flags", () => {
  const role = { contacts: [], tools: ["lookup"], controls: ["read", "send", "edit"], actions: ["read", "edit"] };
  assert.deepEqual(agentOperations(role), ["read()", "send", "edit", "lookup"]);
  const reader = {
    ...role, controls: ["read", "read_source", "read_input", "read_receipt", "inspect_schema"],
    actions: ["read", "inspect_schema"], read_targets: ["source", "receipt"],
  };
  assert.deepEqual(agentOperations(reader), ["read() / read(source=…) / read(input=…) / read(…_id=…)", "inspect_schema", "lookup"]);
  assert.deepEqual(agentOperations(reader, true), ["read(source=…) / read(…_id=…)", "inspect_schema", "lookup"]);
  assert.deepEqual(agentOperations({ ...reader, actions: ["inspect_schema"] }, true), ["inspect_schema", "lookup"]);
  assert.deepEqual(agentOperations(role, true), ["read", "edit", "lookup"]);
  assert.deepEqual(agentOperations({ ...role, controls: [] }), ["lookup"]);
  assert.deepEqual(agentOperations({ ...role, controls: null }), ["read", "edit", "lookup"]);
  assert.deepEqual(agentOperations({ ...role, actions: [] }, true), ["lookup"]);
  assert.deepEqual(agentOperations({ contacts: ["another"], tools: [], write: ["draft"] }), []);
});

test("a workflow, mode, project or baseline change gets a separate draft", () => {
  const keys = [
    draftKey("p", "w", "new"), draftKey("p", "w", "revise"),
    draftKey("p", "w", "revise", "v1"), draftKey("p", "w", "revise", "v2"),
    draftKey("p2", "w", "new"), draftKey("p", "x", "new"),
  ];
  assert.equal(new Set(keys).size, keys.length);
});

const mapping = { ...flow, id: "map", output: "mapping", inventory: true };
const custom = { ...flow, id: "custom", output: "water" };
const files = [
  { id: "a", name: "report.xlsx", size: 12, note: "electricity" },
  { id: "b", name: "report.xlsx", size: 10, note: "output" },
  { id: "c", name: "report.pdf", size: 11, note: "" },
  { id: "d", name: "paste.txt", size: 9, note: "" },
  { id: "e", name: "foreground.json", size: 8, note: "" },
];

test("mapping and foreground accept mixed inputs with only the target node", () => {
  for (const workflow of [flow, mapping, custom]) {
    const plan = initialPlan(workflow, "new", "");
    plan.source_ids = selectedSourceIds(files, plan);
    const nodes = planNodes(catalog, workflow);
    const request = activePlan(plan, workflow, nodes);
    assert.deepEqual(nodes.map(n => n.id), ["study"]);
    assert.equal(request.input_kind, "sources");
    assert.deepEqual(request.source_ids, ["a", "b", "c", "d", "e"]);
    assert.equal(request.inventory, undefined);
    assert.equal(request.all_sources, undefined);
    assert.equal(Object.hasOwn(request, "primaryId"), false);
    assert.ok(hasStandardInput(plan, []));
  }
  assert.deepEqual(inputChoices(flow), ["sources", "standard"]);
  assert.deepEqual(inputChoices(mapping), ["sources", "standard"]);
  assert.deepEqual(inputChoices(custom), ["sources"]);
});

test("old forced standard or conversion drafts restore study details but cannot schedule a preprocessor", () => {
  for (const input_kind of ["external", "standard"]) {
    const plan = restorePlan(mapping, "new", "", JSON.stringify({
      input_kind, inventory: "v1", mode: "revise", base: "v2",
      fields: { scope: "one product", old: "unused" }, notes: "Keep these notes",
      prompts: { "normalize.editor": "prepare", "study.editor": "review" },
      models: { "normalize.editor": "retired" },
    }));
    const request = activePlan(plan, mapping, planNodes(catalog, mapping));
    assert.equal(request.input_kind, "sources");
    assert.deepEqual(request.fields, { scope: "one product" });
    assert.deepEqual(request.prompts, { "study.editor": "review" });
    assert.equal(request.notes, "Keep these notes");
    assert.deepEqual(request.models, {});
    assert.equal(request.inventory, undefined);
    assert.equal(request.mode, "new");
    assert.equal(request.base, undefined);
  }
  assert.ok(REVISION_LOCKED);
  assert.equal(restorePlan(mapping, "new", "", "{invalid").input_kind, "sources");
});

test("an explicit primary file wins over order and cannot silently switch when missing", () => {
  for (const workflow of [mapping, flow]) {
    const plan = initialPlan(workflow, "new", "", { input_kind: "standard" });
    plan.source_ids = selectedSourceIds(files, plan);
    assert.equal(hasStandardInput(plan, []), false);
    plan.primaryId = "e";
    plan.source_ids = selectedSourceIds(files, plan);
    assert.deepEqual(plan.source_ids, ["e", "a", "b", "c", "d"]);
    assert.equal(hasStandardInput(plan, []), true);
    plan.source_ids = selectedSourceIds(files.slice(0, 4), plan);
    assert.equal(hasStandardInput(plan, []), false);
  }
});

test("the saved mapping inventory requires a live version and takes optional attachments", () => {
  const plan = restorePlan(mapping, "new", "", JSON.stringify({
    inputVersion: 2, input_kind: "standard", inventory: "v2", primaryId: "e", all_sources: false, source_ids: [],
  }));
  assert.equal(plan.primaryId, undefined);
  assert.equal(hasStandardInput(plan, [{ version: "v1" }]), false);
  assert.equal(hasStandardInput(plan, [{ version: "v2" }]), true);
  assert.deepEqual(selectedSourceIds(files, plan), []);
  const request = activePlan(plan, mapping, planNodes(catalog, mapping));
  assert.equal(request.inventory, "v2");
  assert.deepEqual(request.source_ids, []);
  plan.source_ids = ["b", "d", "no-longer-present"];
  assert.deepEqual(selectedSourceIds(files, plan), ["b", "d"]);
  plan.input_kind = "sources";
  assert.equal(activePlan(plan, mapping, planNodes(catalog, mapping)).inventory, undefined);
});

test("deselection is by ID and persists across reloads and supplemental uploads", () => {
  const plan = initialPlan(mapping, "new", "", { source_ids: ["b"], all_sources: false });
  assert.deepEqual(selectedSourceIds(files, plan), ["b"]);
  const restored = restorePlan(mapping, "new", "", JSON.stringify({ ...plan, inputVersion: 2 }));
  assert.deepEqual(selectedSourceIds(files, restored), ["b"]);
  restored.source_ids.push("d");
  assert.deepEqual(selectedSourceIds(files, restored), ["b", "d"]);
  restored.input_kind = "standard";
  restored.primaryId = "e";
  assert.deepEqual(selectedSourceIds(files, restored), ["e", "b", "d"]);
});
