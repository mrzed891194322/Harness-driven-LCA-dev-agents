/** workflow cards from /api/workflow/workflows, shared by /plan boards. */
export type WorkflowAgent = {
  kind?: string;
  /** Present only on older cards; v6 GUI cards omit template. */
  template?: string;
  model: string;
  thinking: string;
  model_source?: string;
  gui_model?: string;
  gui_thinking?: string;
  /** Presentation label for the submitting role. The bound spec and flow determine its outcomes. */
  submit?: "artifact" | "verdict";
  /** v6 API: tool package ids. Legacy cards used { plugins, skills }. */
  tools: string[] | { plugins: string[]; skills: string[] };
  system_tools?: string[];
  rules?: string[];
  read: string[];
  write: string[];
  writes?: string[];
  max_turns?: number;
};
export type WorkflowFlowEdge = {
  from: string;
  when?: string | null;
  to: string;
  max?: number;
};

export type WorkflowFlow = {
  start: string;
  edges: WorkflowFlowEdge[];
};

export type WorkflowRuleCard = {
  id: string;
  title: string;
  path: string;
  enabled?: boolean;
  applies_to?: string[] | null;
};

export type WorkflowProduces = {
  spec: string;
  /** slot name → artifacts-relative path */
  slots: Record<string, string>;
};

export type WorkflowBudget = {
  max_dispatches: number;
  max_rework?: number;
  max_check_retries?: number;
  on_exhausted?: string;
  recursion_limit?: number | null;
  same_tool_limit?: number | null;
};

export type WorkflowNode = {
  id: string;
  title: string;
  requires: string[];
  produces: WorkflowProduces;
  /** Node-level inject rules (harness-relative paths), same as Injector step with agent.rules */
  inject?: string[];
  /** v6 node.yaml budget; GUI cards expose this instead of max_rounds. */
  budget?: WorkflowBudget;
  /** Legacy field; prefer budget.max_dispatches. */
  max_rounds?: number;
  /** v6 star-graph hub (node.yaml orchestrator). */
  orchestrator?: string;
  /** Legacy linear flow; v6 GUI synthesizes a star from orchestrator + agents when absent. */
  flow?: WorkflowFlow;
  agents: Record<string, WorkflowAgent>;
};

/** Deliver exits that end a node (host node_graph → END). */
export const STAR_TERMINALS = ["passed", "blocked", "failed", "redo_upstream"] as const;

/** Build the v6 LangGraph star: orchestrator ↔ sub-agents, orchestrator → deliver terminals. */
export function starFlowFromNode(node: WorkflowNode): WorkflowFlow {
  const agents = Object.keys(node.agents);
  const orch =
    node.orchestrator ||
    agents.find((name) => node.agents[name]?.kind === "orchestrator") ||
    agents[0] ||
    "";
  const subs = agents.filter((name) => name !== orch);
  const edges: WorkflowFlowEdge[] = [];
  for (const sub of subs) {
    edges.push({ from: orch, to: sub, when: "send" });
    edges.push({ from: sub, to: orch, when: "send" });
  }
  for (const term of STAR_TERMINALS) {
    const when = term === "passed" ? "deliver_submit" : `deliver_${term}`;
    edges.push({ from: orch, to: term, when });
  }
  return { start: orch, edges };
}

/** Node budget shown as "rounds" in the plan board (orchestrator dispatch cap). */
export function nodeDispatchBudget(node: WorkflowNode): number | undefined {
  const n = node.budget?.max_dispatches ?? node.max_rounds;
  return typeof n === "number" && Number.isFinite(n) ? n : undefined;
}

export function agentToolPackages(agent: WorkflowAgent): string[] {
  if (Array.isArray(agent.tools)) return agent.tools;
  return agent.tools?.plugins || [];
}

export function agentToolSkills(agent: WorkflowAgent): string[] {
  if (Array.isArray(agent.tools)) return [];
  return agent.tools?.skills || [];
}
export type WorkflowCard = {
  id: string;
  title?: string;
  plan_file: string;
  start_rev?: "zero" | "next";
  max_redos?: number;
  nodes: string[];
  /** Global harness/rules/global/*.yaml (Injector step 1) */
  global_rules?: WorkflowRuleCard[];
  details: WorkflowNode[];
};

export const THINKING_LEVELS = ["", "off", "minimal", "low", "medium", "high", "xhigh"];

/** 新工作 -> full-lca (or the first non-revise workflow); 修改工作 -> the workflow with start_rev: next. */
export function workflowForMode(list: WorkflowCard[], mode: "new" | "revise"): WorkflowCard | undefined {
  if (mode === "revise") return list.find((w) => w.start_rev === "next") || list.find((w) => w.id === "revise-lca");
  return list.find((w) => w.id === "full-lca") || list.find((w) => w.start_rev !== "next" && !w.id.startsWith("demo"));
}

/** Plan-page preset picker. Other orchs stay in the catalog for the canvas default and a live run. */
export const PLAN_PRESET_IDS = ["full-lca", "bom", "bom-lci"] as const;

export function presetWorkflows(list: WorkflowCard[]): WorkflowCard[] {
  return PLAN_PRESET_IDS.flatMap((id) => {
    const hit = list.find((w) => w.id === id);
    return hit ? [hit] : [];
  });
}
