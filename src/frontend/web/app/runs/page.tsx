"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Pause, Play } from "lucide-react";
import { Sources } from "../../components/sources";
import { basePath, message, NodePath, Notice, request, send, useText, Workspace } from "../../components/workspace";
import { canResume, localTime, type Catalog, type Project, type Run } from "../../lib/workspace";

function RunPanel({ project, catalog }: { project: Project; catalog: Catalog }) {
  const t = useText();
  const path = basePath(project);
  const [run, setRun] = useState(project.run);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [files, setFiles] = useState(project.sources);
  const [ids, setIds] = useState<string[]>([]);
  const [notes, setNotes] = useState("");
  const [uploading, setUploading] = useState(false);
  const statuses: Record<string, string> = {
    running: t("运行中", "Running"), committed: t("已正式交付", "Committed"), paused: t("已暂停", "Paused"),
    waiting_input: t("等待资料", "Awaiting input"), needs_attention: t("需要处理", "Needs attention"),
    failed: t("运行失败", "Failed"), cancelled: t("用户终止", "Cancelled"),
  };

  const eventNames: Record<string, string> = {
    node: t("启动节点", "Node started"), turn: t("开始工作", "Turn started"), send: t("发送消息", "Message"),
    checkpoint: t("转换完成", "Prepared"), delivery: t("正式交付", "Committed"), rejected: t("拒收", "Rejected"),
  };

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

  async function control(action: "resume" | "stop") {
    setBusy(true); setError("");
    try {
      const updated = await send<Run>(path + "/" + action, action === "resume" ? { source_ids: ids, notes } : undefined);
      setRun(updated);
      if (action === "resume") { setNotes(""); setIds([]); }
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  if (!run) return <div className="lca-empty">
    <h3>{t("本项目尚未运行", "No runs in this project")}</h3>
    <Link className="status-start" href="/plan">{t("填写计划", "Plan a task")}<ArrowRight size={16}/></Link>
  </div>;
  const workflow = catalog.workflows.find(w => w.id === run.workflow);
  const nodeTitle = (id: string) => catalog.nodes.find(node => node.id === id)?.title || id;
  const events = run.events ?? [];
  const resume = canResume(run.status);

  return <div className="lca-split">
    <aside className="lca-stack">
      <h3>{workflow?.title || run.workflow}</h3>
      <div><span role="status" className={"badge badge-" + (resume ? "warn" : run.status === "failed" ? "fail" : "ok")}>
        {statuses[run.status] || run.status}
      </span></div>
      <NodePath nodes={run.nodes.map(nodeTitle)}/>
      <dl className="lca-data">
        {run.nodes[run.index] && <><dt>{t("节点", "Node")}</dt><dd>{nodeTitle(run.nodes[run.index])}</dd></>}
        <dt>{t("运行编号", "Run ID")}</dt><dd>{run.id}</dd>
        {run.version && <><dt>{t("正式版本", "Version")}</dt><dd>{run.version}</dd></>}
      </dl>
      {run.status === "running" && <button type="button" disabled={busy} onClick={() => void control("stop")}><Pause size={16}/>{t("暂停", "Pause")}</button>}
      <Link href={"/results?output=" + encodeURIComponent(run.key || run.output || workflow?.output || "")}>
        {run.status === "committed" ? t("查看正式版本", "View version") : t("查看当前稿", "View working copy")} →
      </Link>
      <Link href="/plan">{t("返回计划", "Back to plan")}</Link>
    </aside>
    <div className="lca-stack">
      <Notice error={error}/>
      {run.reason && <div className="status-banner warn">{run.reason}</div>}
      {resume && <section className="lca-stack">
        <label className="lca-field">{t("继续前可补充说明", "Optional instructions before resuming")}
          <textarea rows={3} value={notes} onChange={e => setNotes(e.target.value)} disabled={busy}/>
        </label>
        <details className="lca-detail">
          <summary>{t("补充资料", "Add sources")} · {ids.length}</summary>
          <fieldset disabled={busy}>
            <Sources path={path} files={files} selected={ids} onBusy={setUploading}
              onChange={(ids, added) => { setIds(ids); setFiles([...new Map([...files, ...added].map(file => [file.id, file])).values()]); }}/>
          </fieldset>
        </details>
        <div className="lca-actions">
          <button type="button" className="primary" disabled={busy || uploading} onClick={() => void control("resume")}>
            <Play size={15}/>{t("继续本次运行", "Resume run")}
          </button>
        </div>
      </section>}
      <h3>{t("执行记录", "Run events")} · {events.length}</h3>
      <div className="lca-timeline">
        {events.map((event, i) => <details key={i} className="lca-detail">
          <summary>
            <small>{i + 1}</small>
            <strong>{eventNames[event.type] || event.type}</strong>
            {event.node != null && <span>{nodeTitle(String(event.node))}</span>}
            {event.agent != null && <span className="badge badge-off">{String(event.agent)}</span>}
            <small>{localTime(event.time)}</small>
          </summary>
          <pre>{JSON.stringify(event, null, 2)}</pre>
        </details>).reverse()}
      </div>
    </div>
  </div>;
}

export default function RunsPage() {
  const t = useText();
  return <Workspace title={t("运行详情", "Runs")}>{view => <RunPanel {...view}/>}</Workspace>;
}
