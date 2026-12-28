export type Source = { id: string; name: string; size: number; note: string };
export type Role = { actions?: string[]; task?: string; prompt?: string; model?: string; contacts: string[]; write: string[]; tools: string[] };
export type NodeSpec = { id: string; title: string; entry?: string; agents: Record<string, Role>; delivery: { by: string } };
export type Workflow = {
  id: string; title: string; description: string; output: string; target: string;
  prepare?: string; inventory: boolean; nodes: string[];
  fields: { id: string; label: string; required: boolean; placeholder: string }[];
};
export type Catalog = { origins: Record<string, string>; projects: string[]; workflows: Workflow[]; nodes: NodeSpec[]; schemas: string[]; tools: string[] };
export type Plan = {
  workflow: string; mode: "new" | "revise"; input_kind: "sources" | "external" | "standard";
  base?: string; inventory?: string; source_ids: string[]; all_sources?: boolean; fields: Record<string, string>;
  models: Record<string, string>; prompts: Record<string, string>; notes: string;
};
export type Preview = { token: string; nodes: NodeSpec[]; output: string };
export type Run = {
  id: string; key?: string; status: string; reason?: string; workflow: string; output: string; index: number;
  nodes: string[]; version?: string; events: { time: string; type: string; message?: string; [key: string]: unknown }[];
};
export type DocumentState = { revision: number; data: Record<string, unknown> };
export type Version = { version: string; parent?: string; changes?: unknown; owner?: string; created_at?: string };
export type Project = {
  project_id: string; sources: Source[]; current: Record<string, DocumentState>;
  history: Record<string, Version[]>; run: Run | null;
};

export const canResume = (status: string) => ["paused", "waiting_input", "needs_attention"].includes(status);

export function draftKey(project: string, workflow: string, mode: Plan["mode"], base = "") {
  return "lca.plan.v1." + JSON.stringify([project, workflow, mode, base]);
}

export function inputChoices(workflow: Workflow, mode: Plan["mode"], base = ""): Plan["input_kind"][] {
  if (workflow.inventory) return workflow.prepare ? ["standard", "external"] : ["standard"];
  if (mode === "revise") return base ? ["standard"] : workflow.prepare ? ["external"] : [];
  return workflow.prepare ? ["sources", "external", "standard"] : ["sources", "standard"];
}

export function initialPlan(workflow: Workflow, mode: Plan["mode"], base: string, saved?: Partial<Plan>): Plan {
  const choices = inputChoices(workflow, mode, base);
  return {
    workflow: workflow.id, mode, ...(mode === "revise" && base ? { base } : {}),
    input_kind: choices.find(kind => kind === saved?.input_kind) ?? choices[0] ?? "standard",
    source_ids: Array.isArray(saved?.source_ids) ? saved.source_ids : [],
    inventory: saved?.inventory, notes: saved?.notes ?? "", fields: saved?.fields ?? {},
    prompts: saved?.prompts ?? {}, models: saved?.models ?? {},
  };
}

export function planNodes(catalog: Catalog, workflow: Workflow, plan: Plan): NodeSpec[] {
  const ids = plan.input_kind === "external" ? [workflow.prepare, workflow.target] : [workflow.target];
  return ids.flatMap(id => catalog.nodes.filter(node => node.id === id));
}

// Do not send hidden settings from a different input route or stale role configuration.
export function activePlan(plan: Plan, workflow: Workflow, nodes: NodeSpec[]): Plan {
  const roles = new Set(nodes.flatMap(node => Object.keys(node.agents).map(id => node.id + "." + id)));
  const visible = (values: Record<string, string>) =>
    Object.fromEntries(Object.entries(values).filter(([name, text]) => roles.has(name) && text.trim()));
  const { inventory, ...rest } = plan;
  return {
    ...rest,
    ...(plan.input_kind === "standard" && workflow.inventory && inventory ? { inventory } : {}),
    fields: Object.fromEntries(workflow.fields.map(({ id }) => [id, plan.fields[id] ?? ""])),
    prompts: visible(plan.prompts), models: visible(plan.models),
  };
}

// Every uploaded file is an input. The first ID identifies the primary inventory.
export function allSourceIds(files: Source[], previous: string[] = [], standard = false): string[] {
  const ids = files.map(file => file.id);
  const available = new Set(ids);
  const prior = previous.find(id => available.has(id));
  const primary = prior ?? (standard ? files.find(file => /\.json$/i.test(file.name))?.id : undefined);
  return primary ? [primary, ...ids.filter(id => id !== primary)] : ids;
}

export function localTime(value?: string) {
  if (!value || Number.isNaN(Date.parse(value))) return value || "";
  return new Date(value).toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" });
}

export function formatSize(size: number) {
  if (size < 1024) return size + " B";
  return size < 1024 ** 2 ? (size / 1024).toFixed(1) + " KB" : (size / 1024 ** 2).toFixed(1) + " MB";
}
