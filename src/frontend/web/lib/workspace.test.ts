import assert from "node:assert/strict";
import test from "node:test";
import {
  activePlan, agentOperations, contactDefault, contactNames, decidePanelTarget, draftKey, initialPlan, isPanelProject,
  newPanelProjectId, panelProjectTime, pickLatestProject, pickPendingPanelProject, planNodes, plansForNode, planTitle,
  projectLabel, restorePlan, selectedSourceIds, REVISION_LOCKED,
  type Catalog, type Workflow,
} from "./workspace.ts";

const flow: Workflow = {
  id: "study", target: "study", output: "foreground", title: "Study", description: "",
  prepare: "normalize", nodes: ["normalize", "study"],
  fields: [{ id: "scope", label: "Scope", required: false, placeholder: "" }],
};
const catalog: Catalog = {
  projects: [], schemas: [], workflows: [flow], tools: [], origins: {},
  nodes: flow.nodes.map(id => ({
    id, title: id, delivery: { by: "editor" },
    agents: { editor: { write: ["foreground"], tools: [], contacts: [] } },
  })),
};

test("expert guidance is opt-in and only submitted for the selected node", () => {
  const nodes = [{ ...catalog.nodes[1], experts: { stock: "Inventory" } }];
  const draft = initialPlan(flow, "new", "");
  assert.equal(activePlan(draft, flow, nodes).expert, undefined);
  const saved = JSON.stringify({ ...draft, inputVersion: 3, expert: "stock" });
  const restored = restorePlan(flow, "new", "", saved);
  assert.equal(activePlan(restored, flow, nodes).expert, "stock");
  assert.equal(activePlan(restored, flow, catalog.nodes).expert, undefined);
  assert.equal(restorePlan({ ...flow, id: "other" }, "new", "", saved).expert, undefined);
  assert.deepEqual(contactNames({ tools: [], contacts: { reviewer: "verify" } }), ["reviewer"]);
  assert.deepEqual(contactNames({ tools: [], contacts: ["editor"] }), ["editor"]);
});

const contactNode = {
  ...catalog.nodes[1], agents: {
    editor: { tools: [], contacts: { reviewer: "check draft", calculator: "compute" } },
    reviewer: { tools: [], contacts: ["editor"] },
    calculator: { tools: [], contacts: [] },
  },
};

test("only changed directions are submitted, using bare role names and preserving multiline notes", () => {
  const nodes = [contactNode];
  const plan = initialPlan(flow, "new", "");
  assert.ok(!Object.hasOwn(activePlan(plan, flow, nodes), "contacts"));
  const long = "核对以下材料\n" + "保留各项计算依据。\n".repeat(500) + "核对后回交。";
  plan.contacts = {
    editor: { calculator: long, reviewer: "  check draft\n" },
    reviewer: { editor: " return to editor " },
  };
  assert.equal(contactDefault(contactNode.agents.editor, "reviewer"), "check draft");
  assert.equal(contactDefault(contactNode.agents.reviewer, "editor"), "");
  const preview = activePlan(plan, flow, nodes);
  assert.deepEqual(preview.contacts, { editor: { calculator: long }, reviewer: { editor: "return to editor" } });
  const saved = JSON.stringify({ ...plan, inputVersion: 3 });
  const restored = restorePlan(flow, "new", "", saved, nodes);
  assert.deepEqual(restored.contacts, preview.contacts);
  assert.deepEqual(activePlan(restored, flow, nodes), preview);
  plan.contacts = { editor: { reviewer: "check draft", calculator: "\t\n" }, reviewer: { editor: "" } };
  assert.ok(!Object.hasOwn(activePlan(plan, flow, nodes), "contacts"));
});

test("drafts cannot grant contacts, reuse another task's notes, or target a removed role", () => {
  const plan = initialPlan(flow, "revise", "v1");
  const nodes = [catalog.nodes[0], contactNode];
  plan.contacts = {
    editor: { reviewer: "ok", editor: "self", missing: "not a role" },
    reviewer: { calculator: "existing role, no contact" },
    "study.editor": { reviewer: "qualified role" },
    unknown: { editor: "no such role" },
  };
  const raw = JSON.stringify(plan);
  assert.deepEqual(restorePlan(flow, "revise", "v1", raw, nodes).contacts, { editor: { reviewer: "ok" } });
  assert.equal(restorePlan(flow, "new", "", raw, nodes).contacts, undefined);
  assert.equal(restorePlan(flow, "revise", "v2", raw, nodes).contacts, undefined);
  const alias = { ...flow, id: "different-plan" };
  assert.equal(restorePlan(alias, "revise", "v1", raw, nodes).contacts, undefined);
  assert.equal(activePlan(plan, alias, nodes).contacts, undefined);
  assert.equal(activePlan(plan, { ...flow, target: "normalize" }, nodes).contacts, undefined);
  assert.equal(activePlan(plan, flow, [{ ...contactNode, agents: { editor: contactNode.agents.editor } }]).contacts, undefined);
  for (const contacts of [null, "old", [], { editor: 1 }, { editor: { reviewer: false } }, { editor: ["reviewer"] }]) {
    assert.equal(restorePlan(flow, "revise", "v1", JSON.stringify({ ...plan, contacts }), nodes).contacts, undefined);
  }
});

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
    ...role, controls: ["read", "read_source", "read_receipt", "inspect_schema"],
    actions: ["read", "inspect_schema"], read_targets: ["source", "receipt"],
  };
  assert.deepEqual(agentOperations(reader), ["read() / read(source=…) / read(…_id=…)", "inspect_schema", "lookup"]);
  assert.deepEqual(agentOperations(reader, true), ["read(source=…) / read(…_id=…)", "inspect_schema", "lookup"]);
  assert.deepEqual(agentOperations({ ...reader, actions: ["inspect_schema"] }, true), ["inspect_schema", "lookup"]);
  assert.deepEqual(agentOperations(role, true), ["read", "edit", "lookup"]);
  assert.deepEqual(agentOperations({ ...role, controls: [] }), ["lookup"]);
  assert.deepEqual(agentOperations({ ...role, controls: null }), ["read", "edit", "lookup"]);
  assert.deepEqual(agentOperations({ ...role, actions: [] }, true), ["lookup"]);
  assert.deepEqual(agentOperations({ contacts: ["another"], tools: [], write: ["draft"] }), []);
});

test("a workflow, mode or baseline change gets a separate draft, independent of any project", () => {
  const keys = [
    draftKey("w", "new"), draftKey("w", "revise"),
    draftKey("w", "revise", "v1"), draftKey("w", "revise", "v2"), draftKey("x", "new"),
    draftKey("w", "revise", "v1", "case-a"), draftKey("w", "revise", "v1", "case-b"),
  ];
  assert.equal(new Set(keys).size, keys.length);
  assert.equal(draftKey("w", "new"), "lca.plan.v2." + JSON.stringify(["w", "new", ""]));
  assert.equal(draftKey("w", "revise", "v1", "case-a"), "lca.plan.v2." + JSON.stringify(["case-a", "w", "revise", "v1"]));
  assert.ok(!draftKey("w", "new").startsWith("lca.plan.v1."));
});

const at = (iso: string, status = "committed") => ({ status, created_at: iso });

test("pickLatestProject prefers a running task, then the newest run, by created_at", () => {
  const projects = ["case-a", "r11-m07", "r11-m08", "r9-m03"];
  assert.equal(pickLatestProject(projects, {
    "case-a": at("2026-12-29T15:00:00+00:00"),
    "r11-m07": at("2026-12-29T13:44:14+00:00"),
    "r11-m08": at("2026-12-29T13:59:24+00:00", "running"),
    "r9-m03": at("2026-12-29T14:30:00+00:00"),
  }), "r11-m08");
  assert.equal(pickLatestProject(projects, {
    "case-a": at("2026-12-29T10:00:00+00:00"),
    "r11-m07": at("2026-12-29T13:44:14+00:00"),
    "r11-m08": at("2026-12-29T13:59:24+00:00"),
    "r9-m03": at("2026-12-29T01:00:00+00:00"),
  }), "r11-m08");
  // Several running tasks: the newest one.
  assert.equal(pickLatestProject(["a", "b"], {
    a: at("2026-12-29T02:00:00+00:00", "running"), b: at("2026-12-29T01:00:00+00:00", "running"),
  }), "a");
});

test("pickLatestProject skips projects without runs or unreadable runs and has fallbacks", () => {
  assert.equal(pickLatestProject(["empty", "done", "broken"], {
    empty: null, done: at("2026-12-29T01:00:00+00:00"), broken: undefined,
  }), "done");
  assert.equal(pickLatestProject(["first", "second"], { first: null, second: null }), "first");
  assert.equal(pickLatestProject(["only"], { only: { status: "paused" } }), "only");
  assert.equal(pickLatestProject([], {}), "default");
});

test("hidden panel project ids use local time and avoid collisions", () => {
  const now = new Date(2026, 11, 29, 9, 5, 7);
  assert.equal(newPanelProjectId([], now), "panel-20261229-090507");
  assert.equal(newPanelProjectId(["panel-20261229-090507"], now), "panel-20261229-090507-2");
  assert.equal(newPanelProjectId(["panel-20261229-090507", "panel-20261229-090507-2"], now), "panel-20261229-090507-3");
  assert.ok(isPanelProject("panel-20261229-090507-3"));
  assert.ok(!isPanelProject("r11-m07-20261229"));
  assert.ok(!isPanelProject("panel-2026"));
  assert.equal(panelProjectTime("panel-20261229-090507-2"), now.getTime());
  assert.equal(panelProjectTime("default"), null);
});

test("a pending panel project is reused only while unstarted and newer than every run", () => {
  const latest = new Date(2026, 11, 29, 22, 0, 0).getTime();
  const candidates = [
    { id: "panel-20261229-215900", run: null, sources: 2 },
    { id: "panel-20261229-220500", run: null, sources: 1 },
    { id: "panel-20261229-220600", run: at("2026-12-29T14:06:00+00:00"), sources: 1 },
    { id: "r11-m09-20261229", run: null, sources: 0 },
  ];
  assert.equal(pickPendingPanelProject(candidates, latest), "panel-20261229-220500");
  assert.equal(pickPendingPanelProject(candidates, null), "panel-20261229-220500");
  assert.equal(pickPendingPanelProject(candidates, new Date(2026, 11, 29, 22, 30, 0).getTime()), null);
  assert.equal(pickPendingPanelProject([], latest), null);
});

test("uploads and new panel tasks reuse an unstarted panel project and otherwise create one", () => {
  const batch = { project_id: "r11-m08-20261229", run: at("2026-12-29T13:59:24+00:00") };
  // Upload or start while a batch case is shown: fresh hidden project.
  assert.deepEqual(decidePanelTarget({ current: batch, pending: null }), { create: true });
  // Shown project never ran, but is not a panel project: still do not write into it.
  assert.deepEqual(decidePanelTarget({ current: { project_id: "default", run: null }, pending: null }), { create: true });
  // After uploading into a fresh panel project, starting reuses it.
  assert.deepEqual(decidePanelTarget({ current: { project_id: "panel-20261229-220500", run: null }, pending: null }),
    { reuse: "panel-20261229-220500" });
  // Pending project found on load or created earlier in this visit, even if not shown.
  assert.deepEqual(decidePanelTarget({ current: batch, pending: "panel-20261229-220500" }), { reuse: "panel-20261229-220500" });
  // A panel project that already ran gets a new one for the next task.
  assert.deepEqual(decidePanelTarget({ current: { project_id: "panel-20261229-220500", run: at("2026-12-29T14:10:00+00:00") }, pending: null }),
    { create: true });
});

const mapping = { ...flow, id: "map", output: "mapping" };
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
    assert.ok(!Object.hasOwn(request, "input_kind"));
    assert.deepEqual(request.source_ids, ["a", "b", "c", "d", "e"]);
    assert.ok(!Object.hasOwn(request, "inventory"));
    assert.equal(request.all_sources, undefined);
    assert.equal(Object.hasOwn(request, "primaryId"), false);
  }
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
    assert.ok(!Object.hasOwn(request, "input_kind"));
    assert.deepEqual(request.fields, { scope: "one product" });
    assert.deepEqual(request.prompts, { "study.editor": "review" });
    assert.equal(request.notes, "Keep these notes");
    assert.deepEqual(request.models, {});
    assert.ok(!Object.hasOwn(request, "inventory"));
    assert.equal(request.mode, "new");
    assert.equal(request.base, undefined);
  }
  const revise = initialPlan(flow, "revise", "v1", {
    revisions: [{ item_id: "I17", request: "按新月报重算" }, { item_id: "T1", request: "  " }],
    notes: "保留运输数据",
  });
  const revised = activePlan(revise, flow, planNodes(catalog, flow));
  assert.equal(revised.mode, "revise");
  assert.equal(revised.base, "v1");
  assert.deepEqual(revised.revisions, [{ item_id: "I17", request: "按新月报重算" }]);
  assert.equal(REVISION_LOCKED, false);
  assert.deepEqual(restorePlan(mapping, "new", "", "{invalid").source_ids, []);
});

test("historical primary JSON and saved-version selectors do not survive a reload", () => {
  const plan = restorePlan(mapping, "new", "", JSON.stringify({
    inputVersion: 2, input_kind: "standard", inventory: "v2", primaryId: "e", all_sources: false, source_ids: ["b","d"],
  }));
  assert.deepEqual(selectedSourceIds(files, plan), ["b", "d"]);
  for (const key of ["primaryId", "inventory", "input_kind", "base"]) {
    assert.ok(!Object.hasOwn(plan, key));
    assert.ok(!Object.hasOwn(activePlan(plan, mapping, planNodes(catalog, mapping)), key));
  }
  plan.source_ids = ["e","a"];
  assert.deepEqual(selectedSourceIds(files, plan), ["a","e"]);
  assert.deepEqual(selectedSourceIds(files.slice(0,4),plan), ["a"]);
});

test("deselection is by ID and persists across reloads and supplemental uploads", () => {
  const plan = initialPlan(mapping, "new", "", { source_ids: ["b"], all_sources: false });
  assert.deepEqual(selectedSourceIds(files, plan), ["b"]);
  const restored = restorePlan(mapping, "new", "", JSON.stringify({ ...plan, inputVersion: 2 }));
  assert.deepEqual(selectedSourceIds(files, restored), ["b"]);
  restored.source_ids.push("d");
  assert.deepEqual(selectedSourceIds(files, restored), ["b", "d"]);
  restored.source_ids.push("e");
  assert.deepEqual(selectedSourceIds(files, restored), ["b","d","e"]);
});

test("project labels prefer a saved name and keep the project id visible", () => {
  assert.equal(projectLabel("panel-1"), "panel-1");
  assert.equal(projectLabel("panel-1", { "panel-1": "废水处理" }), "废水处理 · panel-1");
  assert.equal(projectLabel("panel-1", { "panel-1": "panel-1" }), "panel-1");
  assert.equal(projectLabel("panel-1", {}, "棉布批次"), "棉布批次 · panel-1");
});

test("grouped role displays only its active public operations", () => {
  const operations = ["reader.read", "schema.read", "mapping.record"];
  const role = { ...catalog.nodes[0].agents.editor, operations, tools: ["file_reader.pdf_read"] };
  assert.deepEqual(agentOperations(role), operations);
  assert.deepEqual(agentOperations(role, true), operations);
});

test("revision keeps explicit reading IDs even without a free-text request", () => {
  const revisions = [{ item_id: "I17", evidence_id: "E2", request: "" }];
  const draft = restorePlan(flow, "revise", "v2", JSON.stringify({ revisions }));
  assert.deepEqual(activePlan(draft, flow, planNodes(catalog, flow)).revisions, revisions);
  assert.equal(activePlan({ ...draft, mode: "new" }, flow, []).revisions, undefined);
});
