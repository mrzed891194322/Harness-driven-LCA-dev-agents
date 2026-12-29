export type Source = { id: string; name: string; size: number; note: string };
export type Role = {
  controls?: string[] | null; actions?: string[]; read_targets?: string[]; tools: string[]; contacts: string[];
  task?: string; prompt?: string; model?: string; write?: string[];
};
export type NodeSpec = {
  id: string; title: string; description?: string; output?: string; entry?: string;
  agents: Record<string, Role>; delivery: { by: string };
};
export type Workflow = {
  id: string; title: string; description: string; output: string; target: string;
  prepare?: string; inventory: boolean; nodes: string[];
  fields: { id: string; label: string; required: boolean; placeholder: string; options?: Record<string, string> | null }[];
};
export type Catalog = { origins: Record<string, string>; projects: string[]; workflows: Workflow[]; nodes: NodeSpec[]; schemas: string[]; tools: string[] };
export type Plan = {
  workflow: string; mode: "new" | "revise"; input_kind: "sources" | "standard";
  base?: string; inventory?: string; source_ids: string[]; all_sources?: boolean; fields: Record<string, string>;
  models: Record<string, string>; prompts: Record<string, string>; notes: string;
};
// Explicit primary selection is local to the editor. The API uses source_ids[0].
export type PlanDraft = Plan & { primaryId?: string };
export type Preview = { token: string; nodes: NodeSpec[]; output: string };
export type Run = {
  id: string; key?: string; status: string; reason?: string; workflow: string; output: string; index: number;
  nodes: string[]; version?: string; events: { time: string; type: string; message?: string; [key: string]: unknown }[];
};
export type DocumentState = { revision: number; data: Record<string, unknown> };
export type Version = { version: string; parent?: string; changes?: unknown; owner?: string; created_at?: string; accounting?: unknown };
export type Project = {
  project_id: string; sources: Source[]; current: Record<string, DocumentState>;
  history: Record<string, Version[]>; run: Run | null;
};

// Revision drafts and historical downloads stay available when the editor is locked.
export const REVISION_LOCKED = true;
export const revisionLockMessage = (t: (zh: string, en: string) => string) =>
  t("修订功能暂时锁定，已交付版本仍可查看和下载。", "Revision is temporarily locked. Saved versions remain available to view and download.");

export const canResume = (status: string) => ["paused", "waiting_input", "needs_attention"].includes(status);

export function draftKey(project: string, workflow: string, mode: Plan["mode"], base = "") {
  return "lca.plan.v1." + JSON.stringify([project, workflow, mode, base]);
}

export function inputChoices(workflow: Workflow): Plan["input_kind"][] {
  return workflow.inventory || workflow.output === "foreground" ? ["sources", "standard"] : ["sources"];
}

// The old mapping UI forced "standard" and never offered a choice. Restore study
// details, but only restore an input route explicitly selected in the new editor.
export function restorePlan(workflow: Workflow, mode: Plan["mode"], base: string, raw: string | null): PlanDraft {
  let saved: Partial<PlanDraft> & { inputVersion?: number } = {};
  try { saved = JSON.parse(raw || "{}") ?? {}; } catch { /* ignore corrupt browser storage */ }
  if (saved.inputVersion !== 2) {
    saved = { ...saved, input_kind: "sources", all_sources: true };
  }
  return initialPlan(workflow, mode, base, saved);
}

export function initialPlan(workflow: Workflow, mode: Plan["mode"], base: string, saved?: Partial<PlanDraft>): PlanDraft {
  const kind = inputChoices(workflow).find(value => value === saved?.input_kind) ?? "sources";
  const inventory = kind === "standard" && workflow.inventory ? saved?.inventory : undefined;
  return {
    workflow: workflow.id, mode, ...(mode === "revise" && base ? { base } : {}),
    input_kind: kind, inventory,
    primaryId: kind === "standard" && !inventory ? saved?.primaryId : undefined,
    all_sources: saved?.all_sources !== false,
    source_ids: Array.isArray(saved?.source_ids) ? saved.source_ids : [],
    notes: saved?.notes ?? "", fields: saved?.fields ?? {},
    prompts: saved?.prompts ?? {}, models: saved?.models ?? {},
  };
}

// Older personal plans can have a different ID from their target node.
export function plansForNode(catalog: Catalog, id: string) {
  return catalog.workflows.filter(plan => plan.target === id);
}

export function planTitle(plan: Workflow) {
  return plan.id === plan.target || !plan.title || plan.title === plan.id ? plan.title || plan.id : plan.title + " · " + plan.id;
}

// Several grants share one read tool. Preview targets reflect the bound inputs.
const readCalls = [
  ["read", "draft", "read()"],
  ["read_source", "source", "read(source=…)"],
  ["read_input", "input", "read(input=…)"],
  ["read_receipt", "receipt", "read(…_id=…)"],
];

export function agentOperations(role: Role, preview = false) {
  const names = preview ? role.actions : role.controls ?? role.actions;
  const tools = new Set([...(names ?? []), ...(role.tools ?? [])]);
  const calls = readCalls.filter(([grant, target]) => preview
    ? tools.has("read") && role.read_targets?.includes(target)
    : role.controls?.includes(grant));
  if (!calls.length) return [...tools];
  for (const [grant] of readCalls) tools.delete(grant);
  return [calls.map(([, , call]) => call).join(" / "), ...tools];
}

export function planNodes(catalog: Catalog, workflow: Workflow): NodeSpec[] {
  return catalog.nodes.filter(node => node.id === workflow.target);
}

// A saved inventory can have zero attachments. Never substitute a different file
// if the requested primary source has disappeared between preview and launch.
export function selectedSourceIds(files: Source[], plan: PlanDraft): string[] {
  const chosen = new Set(plan.source_ids);
  const primary = plan.input_kind === "standard" && !plan.inventory ? plan.primaryId : undefined;
  const ids = files.map(file => file.id);
  const selected = ids.filter(id => id !== primary && (plan.all_sources !== false || chosen.has(id)));
  return primary && ids.includes(primary) ? [primary, ...selected] : selected;
}

export function hasStandardInput(plan: PlanDraft, history: Version[]) {
  if (plan.input_kind !== "standard") return true;
  if (plan.inventory) return history.some(row => row.version === plan.inventory);
  return !!plan.primaryId && plan.source_ids[0] === plan.primaryId;
}

// Do not send hidden settings from a different input route or stale role configuration.
export function activePlan(plan: PlanDraft, workflow: Workflow, nodes: NodeSpec[]): Plan {
  const roles = new Set(nodes.flatMap(node => Object.keys(node.agents).map(id => node.id + "." + id)));
  const visible = (values: Record<string, string>) =>
    Object.fromEntries(Object.entries(values).filter(([name, text]) => roles.has(name) && text.trim()));
  return {
    workflow: workflow.id, mode: plan.mode, input_kind: plan.input_kind, notes: plan.notes,
    source_ids: plan.source_ids,
    ...(plan.mode === "revise" && plan.base ? { base: plan.base } : {}),
    ...(plan.input_kind === "standard" && workflow.inventory && plan.inventory ? { inventory: plan.inventory } : {}),
    fields: Object.fromEntries(workflow.fields.map(({ id }) => [id, plan.fields[id] ?? ""])),
    prompts: visible(plan.prompts), models: visible(plan.models),
  };
}

export function localTime(value?: string) {
  if (!value || Number.isNaN(Date.parse(value))) return value || "";
  return new Date(value).toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" });
}

export function formatSize(size: number) {
  if (size < 1024) return size + " B";
  return size < 1024 ** 2 ? (size / 1024).toFixed(1) + " KB" : (size / 1024 ** 2).toFixed(1) + " MB";
}
