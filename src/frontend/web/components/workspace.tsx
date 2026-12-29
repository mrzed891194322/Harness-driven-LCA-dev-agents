"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, CheckCircle2, FolderPlus, RefreshCw } from "lucide-react";
import { apiFetch } from "../lib/api";
import { useLocale } from "../lib/i18n/locale-context";
import { agentOperations, type Catalog, type NodeSpec, type Project } from "../lib/workspace";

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

export function basePath(project: Project) {
  return "projects/" + encodeURIComponent(project.project_id);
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
        <dt>{t("可联系", "Contacts")}</dt><dd>{role.contacts?.join(" · ") || "—"}</dd>
        <dt>{t("可用工具", "Available tools")}</dt><dd>{agentOperations(role, preview).join(" · ") || "—"}</dd>
      </dl>
      {(role.prompt || role.task) && <pre>{role.prompt || role.task}</pre>}
    </details>)}
  </section>;
}

type View = { catalog: Catalog; project: Project };
const key = "lca.active.project";

export function Workspace({ title, children, showProjectControls = true, fixedHeight = false, titleIcon }: { title: string; titleIcon?: ReactNode; children: (view: View) => ReactNode; showProjectControls?: boolean; fixedHeight?: boolean }) {
  const t = useText();
  const [id, setId] = useState("");
  const [view, setView] = useState<View>();
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setError("");
    setView(undefined);
    (async () => {
      const catalog = await request<Catalog>("catalog", { signal });
      const last = localStorage.getItem(key);
      const selected = id || (last && catalog.projects.includes(last) ? last : catalog.projects[0]) || "default";
      const project = await request<Project>("projects/" + encodeURIComponent(selected), { signal });
      if (signal.aborted) return;
      if (!catalog.projects.includes(selected)) catalog.projects.push(selected);
      localStorage.setItem(key, selected);
      setView({ catalog, project });
    })().catch(err => { if (!signal.aborted) setError(message(err)); });
    return () => controller.abort();
  }, [id, reload]);

  return <main className={"settings-card lca-app" + (fixedHeight ? " runs-workspace" : "")}>
    <header className="lca-bar">
      <h2 className={titleIcon ? "workspace-title-with-icon" : undefined}>{titleIcon}{title}</h2>
      {showProjectControls && <div className="lca-actions">
        {view && <label className="inline-field">{t("项目", "Project")}
          <select value={view.project.project_id} onChange={event => { setCreating(false); setId(event.target.value); }}>
            {view.catalog.projects.map(item => <option key={item}>{item}</option>)}
          </select>
        </label>}
        <button type="button" onClick={() => setCreating(!creating)} aria-expanded={creating}>
          <FolderPlus size={16} />{t("新建项目", "New project")}
        </button>
        <button type="button" aria-label={t("刷新", "Refresh")} onClick={() => setReload(n => n + 1)}>
          <RefreshCw size={16} />
        </button>
      </div>}
    </header>
    {creating && <form className="lca-actions" onSubmit={event => {
      event.preventDefault();
      const name = String(new FormData(event.currentTarget).get("id")).trim();
      if (!name || name.startsWith(".") || /[^\p{L}\p{N}_.-]/u.test(name)) {
        setError(t("请用文字、数字、短横线或下划线命名项目。", "Use letters, numbers, hyphens or underscores.")); return;
      }
      setCreating(false); setError(""); setId(name); setReload(n => n + 1);
    }}>
      <input type="text" name="id" aria-label={t("项目名称", "Project name")} autoFocus required placeholder={t("项目名称", "Project name")} />
      <button className="primary">{t("创建或打开", "Create or open")}</button>
      <button type="button" onClick={() => setCreating(false)}>{t("取消", "Cancel")}</button>
    </form>}
    <Notice error={error} />
    {error && !view && <button onClick={() => { setId(""); setReload(n => n + 1); }}>{t("返回项目列表", "Back to projects")}</button>}
    {view ? <div key={view.project.project_id} className={fixedHeight ? "runs-workspace-content" : undefined}>{children(view)}</div>
      : !error && <p role="status">{t("正在载入项目…", "Loading project…")}</p>}
  </main>;
}
