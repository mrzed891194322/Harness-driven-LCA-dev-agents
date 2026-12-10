import test from "node:test";
import assert from "node:assert/strict";
import {
  presetWorkflows,
  starFlowFromNode,
  workflowForMode,
  type WorkflowAgent,
  type WorkflowCard,
  type WorkflowNode,
} from "./workflow-cards.ts";

const wf = (id: string, revise: string | null = null): WorkflowCard => ({ id, plan_file: "x.md", start_rev: revise ? "next" : "zero", nodes: [], details: [] });

const agent = (kind: string): WorkflowAgent => ({
  kind,
  model: "m",
  thinking: "",
  tools: [],
  read: [],
  write: [],
});

test("plan mode picks full-lca / the revise workflow", () => {
  const list = [wf("demo-single"), wf("full-lca"), wf("revise-lca", "full-lca")];
  assert.equal(workflowForMode(list, "new")?.id, "full-lca");
  assert.equal(workflowForMode(list, "revise")?.id, "revise-lca");
  assert.equal(workflowForMode([wf("demo-single")], "revise"), undefined);
});

test("plan preset picker keeps full-lca, bom, and bom-lci", () => {
  const list = [
    wf("bom-extract-01"),
    wf("bom-lci"),
    wf("full-lca"),
    wf("bom"),
    wf("revise-lca", "full-lca"),
    wf("demo-single"),
  ];
  assert.deepEqual(presetWorkflows(list).map((w) => w.id), ["full-lca", "bom", "bom-lci"]);
  assert.deepEqual(presetWorkflows([wf("demo-single")]), []);
});

test("star flow matches v6 LangGraph hub routing", () => {
  const node: WorkflowNode = {
    id: "lca-report",
    title: "LCA计算与报告",
    requires: [],
    produces: { spec: "lca-report", slots: {} },
    orchestrator: "orchestrator",
    agents: {
      orchestrator: agent("orchestrator"),
      writer: agent("worker"),
      reviewer: agent("reviewer"),
    },
  };
  const flow = starFlowFromNode(node);
  assert.equal(flow.start, "orchestrator");
  assert.deepEqual(
    flow.edges.filter((e) => e.to === "writer" || e.from === "writer"),
    [
      { from: "orchestrator", to: "writer", when: "send" },
      { from: "writer", to: "orchestrator", when: "send" },
    ],
  );
  assert.ok(flow.edges.some((e) => e.from === "orchestrator" && e.to === "passed" && e.when === "deliver_submit"));
  assert.ok(flow.edges.some((e) => e.to === "redo_upstream"));
});
