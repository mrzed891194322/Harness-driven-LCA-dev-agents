"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { ActivitySummary } from "../../components/runs/activity-summary";
import { AgentStream } from "../../components/runs/agent-stream";
import { basePath, message, Notice, request, send, useText, Workspace } from "../../components/workspace";
import type { Catalog, Project, Run } from "../../lib/workspace";

function RunPanel({ project, catalog }: { project: Project; catalog: Catalog }) {
  const t = useText();
  const path = basePath(project);
  const [run, setRun] = useState(project.run);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // The panel may switch to a newer run without remounting this view.
  useEffect(() => { setRun(project.run); }, [project.project_id, project.run]);
  useEffect(() => {
    if (!run || run.status !== "running" || busy) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const latest = await request<Run>(path + "/run", { signal });
        if (!signal.aborted) { setRun(latest); setError(""); }
      } catch (err) { if (!signal.aborted) setError(message(err)); }
      if (!signal.aborted) timer = setTimeout(refresh, 2000);
    }
    timer = setTimeout(refresh, 1300);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [run?.status, busy, path]);

  async function pause() {
    setBusy(true); setError("");
    try {
      const updated = await send<Run>(path + "/stop", undefined);
      setRun(updated);
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  if (!run) return <div className="lca-empty">
    <h3>{t("尚无运行", "No runs yet")}</h3>
    <Link className="status-start" href="/plan">{t("填写计划", "Plan a task")}<ArrowRight size={16}/></Link>
  </div>;
  const nodeTitle = (id: string) => catalog.nodes.find(node => node.id === id)?.title || id;

  return <div className="lca-stack run-panel">
    <Notice error={error}/>
    {project.name && <p>{project.name} · {project.project_id}</p>}
    {run.baseline && <p>{t("本轮从父版修订", "Revising from parent")} · {project.name || project.project_id} · {run.baseline}</p>}
    <AgentStream key={path + "/" + run.id} run={run} path={path} nodeTitle={nodeTitle}
      sidebar={items => <ActivitySummary run={run} items={items} nodeTitle={nodeTitle} busy={busy} onPause={() => void pause()}/>}/>
  </div>;
}

export default function RunsPage() {
  const t = useText();
  return <Workspace title={t("运行详情", "Runs")} fixedHeight>{view => <RunPanel {...view}/>}</Workspace>;
}
