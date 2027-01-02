export type Source = { id: string; name: string; size: number; note: string };
export type Role = {
  operations?: string[]; controls?: string[] | null; actions?: string[]; read_targets?: string[]; tools: string[]; contacts: string[] | Record<string, string>;
  task?: string; prompt?: string; model?: string; write?: string[];
};
export function contactNames(role: Role): string[] {
  return Array.isArray(role.contacts) ? role.contacts : Object.keys(role.contacts ?? {});
}
export function contactDefault(role: Role, name: string): string {
  return Array.isArray(role.contacts) ? "" : role.contacts[name] ?? "";
}
export type NodeSpec = {
  id: string; title: string; description?: string; output?: string; entry?: string;
  experts?: Record<string, string>;
  agents: Record<string, Role>; delivery: { by: string };
};
export type Workflow = {
  id: string; title: string; description: string; output: string; target: string;
  prepare?: string; nodes: string[];
  fields: { id: string; label: string; required: boolean; placeholder: string; options?: Record<string, string> | null }[];
};
export type Catalog = { origins: Record<string, string>; projects: string[]; project_names?: Record<string, string>; workflows: Workflow[]; nodes: NodeSpec[]; schemas: string[]; tools: string[] };
export type ItemRevision = { item_id: string; request: string; evidence_id?: string };
export const canRevise = (output: string) => output === "foreground" || output === "model";
export type ParentItem = {
  item_id: string; label: string; quantity: unknown; unit: string; refs: string[];
};
export type Plan = {
  workflow: string; mode: "new" | "revise";
  expert?: string;
  contacts?: Record<string, Record<string, string>>;
  base?: string; revisions?: ItemRevision[];
  source_ids: string[]; all_sources?: boolean; fields: Record<string, string>;
  models: Record<string, string>; prompts: Record<string, string>; notes: string;
};
export type PlanDraft = Plan;
export type Preview = {
  token: string; nodes: NodeSpec[]; output: string;
  revision_notes?: { id: string; name: string; content: string; kind?: string };
  parent_items?: ParentItem[];
};
export type Run = {
  id: string; key?: string; status: string; reason?: string; workflow: string; output: string; index: number;
  nodes: string[]; version?: string; created_at?: string; finished_at?: string;
  mode?: string; baseline?: string;
  events: { time: string; type: string; message?: string; [key: string]: unknown }[];
};
export type DocumentState = { revision: number; data: Record<string, unknown> };
export type Version = {
  version: string; parent?: string; changes?: unknown; owner?: string; created_at?: string;
  reviews?: unknown; revision?: number; accounting?: unknown; unreviewed_reason?: unknown;
  calculations?: unknown; supporting_calculations?: unknown; unresolved_calculations?: unknown;
  build?: unknown; systems?: unknown;
  metadata?: { source_ids?: string[]; sources?: { id: string; name: string }[] };
};
export type Project = {
  project_id: string; name?: string; sources: Source[]; current: Record<string, DocumentState>;
  history: Record<string, Version[]>; run: Run | null;
};

export function projectLabel(projectId: string, names?: Record<string, string>, fallback = "") {
  const name = (names?.[projectId] || fallback || "").trim();
  return name && name !== projectId ? name + " · " + projectId : projectId;
}

// Revision drafts and historical downloads stay available when the editor is locked.
export const REVISION_LOCKED = false;
export const revisionLockMessage = (t: (zh: string, en: string) => string) =>
  t("修订功能暂时锁定，已交付版本仍可查看和下载。", "Revision is temporarily locked. Saved versions remain available to view and download.");

export const canResume = (status: string) => ["paused", "waiting_input", "needs_attention"].includes(status);

// New-task drafts stay independent of the hidden panel project.
// Revision drafts are split by project so two studies do not share item notes.
export function draftKey(workflow: string, mode: Plan["mode"], base = "", project = "") {
  return mode === "revise"
    ? "lca.plan.v2." + JSON.stringify([project, workflow, mode, base])
    : "lca.plan.v2." + JSON.stringify([workflow, mode, base]);
}

export function reviseHref(project: string, workflow: string, base: string) {
  return "/plan?" + new URLSearchParams({ project, workflow, base });
}

export type RunSummary = Pick<Run, "status"> & { created_at?: string };

function runTime(run: RunSummary | null | undefined) {
  const time = Date.parse(run?.created_at ?? "");
  return Number.isNaN(time) ? -Infinity : time;
}

function newest(ids: string[], runs: Record<string, RunSummary | null | undefined>) {
  // Ties keep the later name so the choice is stable across reloads.
  return ids.reduce((best, id) => runTime(runs[id]) >= runTime(runs[best]) ? id : best);
}

/**
 * Choose the project the panel shows without asking the user.
 * A running task wins (newest created_at); otherwise the newest run by created_at;
 * otherwise the first listed project; "default" when nothing is listed.
 * "runs" maps project ids to their current run, or null/undefined when absent or unreadable.
 */
export function pickLatestProject(projects: string[], runs: Record<string, RunSummary | null | undefined>): string {
  if (!projects.length) return "default";
  const running = projects.filter(id => runs[id]?.status === "running");
  if (running.length) return newest(running, runs);
  const started = projects.filter(id => runs[id]);
  if (started.length) return newest(started, runs);
  return projects[0];
}

// Hidden projects created by the panel itself: panel-YYYYMMDD-HHMMSS, optional -N suffix.
const PANEL_ID = /^panel-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-(\d+))?$/;

export function isPanelProject(id: string) {
  return PANEL_ID.test(id);
}

/** Local-time stamp encoded in a panel project id, in milliseconds; null for other ids. */
export function panelProjectTime(id: string): number | null {
  const m = PANEL_ID.exec(id);
  if (!m) return null;
  return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]).getTime();
}

export function newPanelProjectId(existing: Iterable<string>, now = new Date()) {
  const pad = (n: number) => String(n).padStart(2, "0");
  const base = "panel-" + now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate())
    + "-" + pad(now.getHours()) + pad(now.getMinutes()) + pad(now.getSeconds());
  const taken = new Set(existing);
  if (!taken.has(base)) return base;
  let n = 2;
  while (taken.has(base + "-" + n)) n++;
  return base + "-" + n;
}

export type PanelCandidate = { id: string; run: RunSummary | null | undefined; sources: number };

/**
 * A panel project created for this visit that has not run yet can be reused, so files
 * uploaded on the plan page are still there when the task starts. It qualifies only
 * when it has no run and its stamp is newer than the latest run anywhere.
 */
export function pickPendingPanelProject(candidates: PanelCandidate[], latestRunAt: number | null): string | null {
  const open = candidates.filter(c => isPanelProject(c.id) && !c.run
    && (latestRunAt === null || (panelProjectTime(c.id) ?? -Infinity) > latestRunAt));
  if (!open.length) return null;
  return open.reduce((best, c) => {
    const a = panelProjectTime(c.id)!, b = panelProjectTime(best.id)!;
    return a > b || (a === b && c.id.localeCompare(best.id, undefined, { numeric: true }) > 0) ? c : best;
  }).id;
}

export type PanelTargetInput = {
  current: { project_id: string; run: RunSummary | null | undefined };
  /** Unstarted panel project of this visit (found on load or created here). */
  pending: string | null;
};

/**
 * Decide where a panel upload or a new panel task goes.
 * Reuse the current project when it is an unstarted panel project, or the pending
 * unstarted panel project of this visit.
 * Otherwise a fresh hidden panel project is needed.
 */
export function decidePanelTarget({ current, pending }: PanelTargetInput):
  { reuse: string } | { create: true } {
  if (isPanelProject(current.project_id) && !current.run) return { reuse: current.project_id };
  if (pending) return { reuse: pending };
  return { create: true };
}

// Only restore visible study settings and the explicit file selection.
export function restorePlan(workflow: Workflow, mode: Plan["mode"], base: string, raw: string | null, nodes: NodeSpec[] = []): PlanDraft {
  let saved: Partial<PlanDraft> & { inputVersion?: number } = {};
  try { saved = JSON.parse(raw || "{}") ?? {}; } catch { /* ignore corrupt browser storage */ }
  if (saved.inputVersion !== 2 && saved.inputVersion !== 3) {
    saved = { ...saved, all_sources: true };
  }
  const draft = initialPlan(workflow, mode, base, saved);
  if (saved.mode === mode && (saved.base ?? "") === base) {
    Object.assign(draft, contactOverrides(saved, workflow, nodes));
  }
  return draft;
}

export function initialPlan(workflow: Workflow, mode: Plan["mode"], base: string, saved?: Partial<PlanDraft>): PlanDraft {
  return {
    workflow: workflow.id, mode, ...(mode === "revise" && base ? { base } : {}),
    all_sources: saved?.all_sources !== false,
    source_ids: Array.isArray(saved?.source_ids) ? saved.source_ids : [],
    notes: saved?.notes ?? "", fields: saved?.fields ?? {},
    ...(saved?.expert && saved.workflow === workflow.id ? { expert: saved.expert } : {}),
    prompts: saved?.prompts ?? {}, models: saved?.models ?? {},
    revisions: Array.isArray(saved?.revisions) ? saved.revisions.filter(item =>
      item && typeof item.item_id === "string" && typeof item.request === "string") : [],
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
  ["read_receipt", "receipt", "read(…_id=…)"],
];

export function agentOperations(role: Role, preview = false) {
  if (role.operations) return role.operations;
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

// A JSON export has the same status as any other selected file.
export function selectedSourceIds(files: Source[], plan: PlanDraft): string[] {
  const chosen = new Set(plan.source_ids);
  return files.map(file => file.id).filter(id => plan.all_sources !== false || chosen.has(id));
}

// A contact note belongs to an existing direction on the target node. Never
// infer contacts or additional permissions from a browser draft.
function contactOverrides(plan: Partial<Plan>, workflow: Workflow, nodes: NodeSpec[]): Pick<Plan, "contacts"> {
  const agents = nodes.find(node => node.id === workflow.target)?.agents;
  if (!agents || plan.workflow !== workflow.id || !plan.contacts || Array.isArray(plan.contacts)) return {};
  const overrides = new Map<string, Record<string, string>>();
  for (const [name, role] of Object.entries(agents)) {
    const notes = plan.contacts[name];
    if (!notes || typeof notes !== "object" || Array.isArray(notes)) continue;
    const changed = new Map<string, string>();
    for (const to of contactNames(role)) {
      if (to === name || !Object.hasOwn(agents, to)) continue;
      const text = typeof notes[to] === "string" ? notes[to].trim() : "";
      if (text && text !== contactDefault(role, to).trim()) changed.set(to, text);
    }
    if (changed.size) overrides.set(name, Object.fromEntries(changed));
  }
  return overrides.size ? { contacts: Object.fromEntries(overrides) } : {};
}

// Do not send hidden settings from a different input route or stale role configuration.
export function activePlan(plan: PlanDraft, workflow: Workflow, nodes: NodeSpec[]): Plan {
  const experts = nodes.find(node => node.id === workflow.target)?.experts ?? {};
  const roles = new Set(nodes.flatMap(node => Object.keys(node.agents).map(id => node.id + "." + id)));
  const visible = (values: Record<string, string>) =>
    Object.fromEntries(Object.entries(values).filter(([name, text]) => roles.has(name) && text.trim()));
  const revisions = (plan.revisions ?? []).filter(item => item.item_id.trim() && (item.request.trim() || item.evidence_id?.trim()));
  return {
    workflow: workflow.id, mode: plan.mode, notes: plan.notes,
    ...contactOverrides(plan, workflow, nodes),
    ...(plan.expert && Object.hasOwn(experts, plan.expert) ? { expert: plan.expert } : {}),
    source_ids: plan.source_ids,
    ...(plan.mode === "revise" && plan.base ? { base: plan.base } : {}),
    ...(plan.mode === "revise" && revisions.length ? { revisions } : {}),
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
