"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { ArrowRight, CheckCircle2, RefreshCw } from "lucide-react";
import { apiFetch } from "../lib/api";
import { useLocale } from "../lib/i18n/locale-context";
import {
  agentOperations, contactNames, isPanelProject, pickLatestProject, pickPendingPanelProject,
  type Catalog, type NodeSpec, type PanelCandidate, type Project, type Run,
} from "../lib/workspace";

export function useText() {
  const { locale } = useLocale();
  return (zh: string, en: string) => locale === "zh" ? zh : en;
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch("/api/lca/" + path, { cache: "no-store", ...init });
  const data = await response.json();
  if (!response.ok) {
    const detail = data?.detail ?? response.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

export function send<T>(path: string, body: unknown, method = "POST") {
  return request<T>(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

export function projectPath(projectId: string) {
  return "projects/" + encodeURIComponent(projectId);
}

export function basePath(project: Project) {
  return projectPath(project.project_id);
}

export function Notice({ error }: { error: string }) {
  return error ? <div className="status-banner error" role="alert">{error}</div> : null;
}

export function NodePath({ nodes }: { nodes: string[] }) {
  return <div className="lca-path">
    {nodes.map((name, index) => <span key={index}>
      {index > 0 && <ArrowRight size={15} aria-hidden="true" />}{name}
    </span>)}
  </div>;
}

export function ReadHint() {
  const t = useText();
  return <small>{t("read 用参数选择读取目标，inspect_schema 等工具单独调用。", "Arguments select what read retrieves. Tools such as inspect_schema are separate calls.")}</small>;
}

export function Roles({ node, preview = false }: { node: NodeSpec; preview?: boolean }) {
  const t = useText();
  return <section className="lca-stack">
    <h3>{node.title || node.id}</h3>
    {node.description && <p>{node.description}</p>}
    <ReadHint/>
    {Object.entries(node.agents).map(([id, role]) => <details className="lca-detail" key={id}>
      <summary>
        <strong>{id}</strong>
        {node.entry === id && <span className="badge badge-off">{t("入口", "Entry")}</span>}
        {node.delivery.by === id && <span className="badge badge-ok"><CheckCircle2 size={13} /> {t("交卷人", "Submitter")}</span>}
        <small>{role.model}</small>
      </summary>
      <dl className="lca-data">
        <dt>{t("可联系", "Contacts")}</dt><dd>{contactNames(role.contacts).join(" · ") || "—"}</dd>
        <dt>{t("可用工具", "Available tools")}</dt><dd>{agentOperations(role, preview).join(" · ") || "—"}</dd>
      </dl>
      {(role.prompt || role.task) && <pre>{role.prompt || role.task}</pre>}
    </details>)}
  </section>;
}

async function mapLimit<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const out: R[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      out[index] = await fn(items[index]);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return out;
}

export type Resolved = {
  catalog: Catalog;
  project: Project;
  /** Unstarted hidden panel project that the plan page should continue, if any. */
  pendingPanel: string | null;
};

/**
 * Find the current or latest run across every listed project, without showing a choice.
 * Only ids returned by the catalog are queried, so no project directory is created here.
 * On the plan page, an unstarted panel project newer than every run is preferred so
 * files uploaded there stay visible until the task starts.
 */
export async function resolveWorkspace(options: { plan: boolean; preferred?: string | null; signal?: AbortSignal }): Promise<Resolved> {
  const { signal } = options;
  const catalog = await request<Catalog>("catalog", { signal });
  const ids = catalog.projects ?? [];
  const runs: Record<string, Run | null | undefined> = {};
  await mapLimit(ids, 6, async id => {
    try { runs[id] = await request<Run | null>(projectPath(id) + "/run", { signal }); }
    catch { runs[id] = undefined; }
  });
  if (signal?.aborted) throw new DOMException("aborted", "AbortError");
  const latest = pickLatestProject(ids, runs);
  let pendingPanel: string | null = null;
  let selected = options.preferred && ids.includes(options.preferred) ? options.preferred : latest;
  if (options.plan && !(options.preferred && ids.includes(options.preferred))) {
    const times = ids.map(id => Date.parse(runs[id]?.created_at ?? "")).filter(time => !Number.isNaN(time));
    const latestRunAt = times.length ? Math.max(...times) : null;
    const candidates: PanelCandidate[] = [];
    await mapLimit(ids.filter(id => isPanelProject(id) && !runs[id]), 6, async id => {
      try {
        const detail = await request<Project>(projectPath(id), { signal });
        candidates.push({ id, run: detail.run, sources: detail.sources.length });
      } catch { /* skip unreadable panel projects */ }
    });
    pendingPanel = pickPendingPanelProject(candidates, latestRunAt);
    if (pendingPanel) selected = pendingPanel;
  }
  const project = await request<Project>(projectPath(selected), { signal });
  return { catalog, project, pendingPanel };
}

export type View = Resolved & {
  /** Show another project in place, e.g. a hidden panel project just created for an upload. */
  adopt: (project: Project, pendingPanel?: string | null) => void;
  /** Results page reports unsaved edits so automatic re-selection does not discard them. */
  setHold: (hold: boolean) => void;
};

const FOLLOW_INTERVAL_MS = 5000;

export function Workspace({ title, children, fixedHeight = false, titleIcon }: { title: string; titleIcon?: ReactNode; children: (view: View) => ReactNode; fixedHeight?: boolean }) {
  const t = useText();
  const pathname = usePathname();
  const plan = pathname?.startsWith("/plan") ?? false;
  const runs = pathname?.startsWith("/runs") ?? false;
  const [view, setView] = useState<Resolved>();
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const hold = useRef(false);
  const viewRef = useRef<Resolved | undefined>(undefined);
  viewRef.current = view;

  const load = useCallback(async (signal: AbortSignal | undefined, quiet: boolean) => {
    try {
      const preferred = new URLSearchParams(window.location.search).get("project");
      const next = await resolveWorkspace({ plan, preferred, signal });
      if (signal?.aborted) return;
      setView(next);
      setError("");
    } catch (err) {
      if (signal?.aborted) return;
      if (!quiet || !viewRef.current) setError(message(err));
    }
  }, [plan]);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    void load(controller.signal, false);
    return () => controller.abort();
  }, [load, reload, pathname]);

  // Follow the batch: on the runs page keep re-checking which run is current or latest,
  // so the next case of a batch appears without a manual refresh.
  const loaded = !!view;
  useEffect(() => {
    if (!runs || !loaded) return;
    const controller = new AbortController();
    const timer = setInterval(() => {
      const current = viewRef.current;
      if (hold.current || !current || current.project.run?.status === "running") return;
      void (async () => {
        try {
          const preferred = new URLSearchParams(window.location.search).get("project");
          const next = await resolveWorkspace({ plan: false, preferred, signal: controller.signal });
          if (controller.signal.aborted || hold.current) return;
          const before = viewRef.current;
          if (!before || before.project.project_id !== next.project.project_id
            || before.project.run?.id !== next.project.run?.id
            || before.project.run?.status !== next.project.run?.status) setView(next);
        } catch { /* keep showing the current run */ }
      })();
    }, FOLLOW_INTERVAL_MS);
    return () => { controller.abort(); clearInterval(timer); };
  }, [runs, loaded]);

  const adopt = useCallback((project: Project, pendingPanel: string | null = project.project_id) => {
    setView(old => old ? { ...old, project, pendingPanel } : old);
  }, []);
  const setHold = useCallback((value: boolean) => { hold.current = value; }, []);

  return <main className={"settings-card lca-app" + (fixedHeight ? " runs-workspace" : "")}>
    <header className="lca-bar">
      <h2 className={titleIcon ? "workspace-title-with-icon" : undefined}>{titleIcon}{title}</h2>
      <div className="lca-actions">
        <button type="button" aria-label={t("刷新", "Refresh")} onClick={() => setReload(n => n + 1)}>
          <RefreshCw size={16} />
        </button>
      </div>
    </header>
    <Notice error={error} />
    {error && !view && <button onClick={() => setReload(n => n + 1)}>{t("重试", "Retry")}</button>}
    {view ? <div className={fixedHeight ? "runs-workspace-content" : undefined}>
      {children({ ...view, adopt, setHold })}
    </div>
      : !error && <p role="status">{t("正在载入…", "Loading…")}</p>}
  </main>;
}
