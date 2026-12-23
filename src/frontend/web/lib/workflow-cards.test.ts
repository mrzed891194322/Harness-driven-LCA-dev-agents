import test from "node:test";
import assert from "node:assert/strict";
import {
  starFlowFromNode,
  standardWorkflow,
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

test("plan only offers the standard workflow", () => {
  assert.equal(standardWorkflow([wf("bom"), wf("full-lca")])?.id, "full-lca");
  assert.equal(standardWorkflow([wf("demo-single"), wf("revise-lca")]), undefined);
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
