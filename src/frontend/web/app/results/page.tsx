"use client";

import { useState, useEffect } from "react";
import { Download, FilePenLine, Save } from "lucide-react";
import Link from "next/link";
import { JsonTreeView } from "../../components/results/json-tree-view";
import { basePath, message, Notice, request, send, useText, Workspace } from "../../components/workspace";
import { resultRow } from "../../lib/result-preview";
import { canResume, localTime, REVISION_LOCKED, revisionLockMessage, type Project, type Catalog, type DocumentState, type Version } from "../../lib/workspace";

function InventoryTable({ data }: { data: DocumentState["data"] }) {
  const t = useText();
  const [limit, setLimit] = useState(50);
  const items = (data.data as { items?: unknown } | null)?.items;
  if (!Array.isArray(items) || !items.length) return null;
  const states: Record<string, string> = {
    known: t("已知", "Known"), unknown: t("未知", "Unknown"), not_applicable: t("不适用", "Not applicable"),
    matched: t("已匹配", "Matched"), proxy: t("代理过程", "Proxy"), pending: t("待核对", "Pending"),
    unmatched: t("未匹配", "Unmatched"), excluded: t("已排除", "Excluded"),
  };
  return <div className="lca-table">
    <table>
      <thead><tr>
        <th>ID</th><th>{t("流或清单引用", "Flow / inventory")}</th>
        <th>{t("数量或映射", "Quantity / mapping")}</th>
        <th>{t("状态与依据", "State and evidence")}</th>
      </tr></thead>
      <tbody>{items.slice(0, limit).map((item, index) => {
        const row = resultRow(item);
        return <tr key={index}>
          <td>{String(item?.id ?? index + 1)}</td>
          <td>{row.flow}{row.refs.map(ref => <div key={ref}><small>{ref}</small></div>)}</td>
          <td>
            {row.amount !== "—" || !row.selected ? <div>{row.amount}</div> : null}
            {row.provider && <div>{row.provider}</div>}
            {row.selected && <small>{row.selected}</small>}
          </td>
          <td>
            <strong>{Object.hasOwn(states, row.state) ? states[row.state] : row.state}</strong>
            {row.reason && <p>{row.reason}</p>}
            <details>
              <summary>{t("查看依据", "Details")}</summary>
              <pre>{JSON.stringify(item, null, 2)}</pre>
            </details>
          </td>
        </tr>;
      })}</tbody>
    </table>
    {items.length > limit && <button onClick={() => setLimit(n => n + 50)}>{t("显示更多", "More rows")}</button>}
  </div>;
}

function DataView({ project, output, version, onDirty, onSave }: {
  project: Project; output: string; version?: Version; onDirty: (dirty: boolean) => void; onSave: (data: DocumentState) => void;
}) {
  const t = useText();
  const path = basePath(project);
  const historyPath = path + "/history/" + encodeURIComponent(output) + "/" + encodeURIComponent(version?.version || "");
  const [doc, setDoc] = useState<DocumentState | undefined>(version ? undefined : project.current[output]);
  const [draft, setDraft] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const editable = !version && project.run && (project.run.key || project.run.output) === output && canResume(project.run.status);
  useEffect(() => {
    if (!version) return;
    const controller = new AbortController();
    const { signal } = controller;
    request<DocumentState["data"]>(historyPath, { signal })
      .then(data => { if (!signal.aborted) setDoc({ revision: 0, data }); })
      .catch(err => { if (!signal.aborted) setError(message(err)); });
    return () => controller.abort();
  }, [historyPath, version]);

  function change(value: string | null) {
    setDraft(value); setError(""); setSaved(false); onDirty(value !== null);
  }
  async function save() {
    if (!doc || draft === null || !editable) return;
    setPending(true); setError("");
    try {
      const data = JSON.parse(draft);
      if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error(t("主文件应是 JSON 对象。", "Expected a JSON object."));
      const updated = await send<DocumentState>(path + "/current/" + encodeURIComponent(output), { revision: doc.revision, data }, "PUT");
      onSave(updated);
      setDoc(updated); change(null); setSaved(true);
    } catch (err) { setError(message(err)); }
    finally { setPending(false); }
  }

  if (!doc) return error ? <Notice error={error}/> : <p>{version ? t("正在读取版本…", "Loading version…") : t("尚无工作稿。", "No working copy yet.")}</p>;
  const json = JSON.stringify(doc.data, null, 2);
  const coverage: Record<string, string> = { complete: t("完整", "Complete"), partial: t("部分", "Partial"), no_data: t("无数据", "No data") };
  return <article className="lca-stack results-document">
    <header className="lca-bar">
      <h3>{output}.json · {version?.version ?? t("工作修订 ", "Draft revision ") + doc.revision}</h3>
      <div className="lca-actions">
        {editable && draft === null && <button onClick={() => change(json)}><FilePenLine size={15}/>{t("编辑工作稿", "Edit draft")}</button>}
        {version && <a className="lca-link" href={"/api/lca/" + historyPath + "/archive"} download><Download size={15}/>ZIP</a>}
        <button onClick={() => {
          const link = document.createElement("a");
          link.href = URL.createObjectURL(new Blob([json], { type: "application/json" }));
          link.download = output + "-" + (version?.version || "draft") + ".json";
          link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        }}><Download size={15}/> JSON</button>
      </div>
    </header>
    <div className="lca-actions">
      <span className={"badge " + (version ? "badge-ok" : "badge-warn")}>
        {version ? t("已交付 · 只读", "Committed · read only") : t("当前工作稿", "Working copy")}
      </span>
      {doc.data.coverage != null && <span>{t("覆盖程度", "Coverage")} · {coverage[String(doc.data.coverage)] ?? String(doc.data.coverage)}</span>}
      {version?.parent && <small>{t("父版", "Parent")} · {version.parent}</small>}
    </div>
    <Notice error={error}/>
    {saved && <div className="status-banner" role="status">{t("工作稿已更新。继续运行后，由交卷人决定何时提交。", "Draft updated. Resume the run for the submitter to decide when to deliver.")}</div>}
    {draft !== null ? <>
      <textarea className="lca-code" spellCheck={false} rows={20} aria-label={t("编辑主文件", "Edit working copy")}
        value={draft} disabled={pending} onChange={e => change(e.target.value)} />
      <div className="lca-actions">
        <button className="primary" disabled={pending} onClick={() => void save()}><Save size={15}/>{t("保存工作稿", "Save draft")}</button>
        <button disabled={pending} onClick={() => change(null)}>{t("取消编辑", "Cancel")}</button>
      </div>
    </> : <>
      {Array.isArray(doc.data.gaps) && doc.data.gaps.length > 0 && <div className="status-banner warn">
        <strong>{t("缺口", "Gaps")}</strong>
        {doc.data.gaps.map((gap, index) => <p key={index}>{String(gap)}</p>)}
      </div>}
      {Array.isArray(doc.data.evidence) && doc.data.evidence.length > 0 && <div className="lca-box">
        <strong>{t("查证依据", "Evidence checked")}</strong>
        {doc.data.evidence.map((evidence, index) => <p key={index}>{String(evidence)}</p>)}
      </div>}
      <InventoryTable data={doc.data}/>
      {version && <details className="lca-detail">
        <summary>{t("版本记录与变更", "Version and changes")}</summary>
        <pre>{JSON.stringify(version, null, 2)}</pre>
      </details>}
      <details className="lca-detail">
        <summary>{t("完整 JSON", "Full JSON")}</summary>
        <JsonTreeView text={json}/>
        <pre>{json}</pre>
      </details>
    </>}
  </article>;
}

function Documents({ catalog, project }: { catalog: Catalog; project: Project }) {
  const t = useText();
  const keys = [...new Set([...Object.keys(project.current), ...Object.keys(project.history).filter(key => project.history[key].length)])];
  const requested = new URLSearchParams(window.location.search).get("output") || "";
  const [output, setOutput] = useState(keys.includes(requested) ? requested : keys[0]);
  const [versionId, setVersion] = useState(project.run?.status === "committed" && project.run.output === output ? project.run.version : "");
  const [dirty, setDirty] = useState(false);
  const [current, setCurrent] = useState(project.current);
  const versions = project.history[output] || [];
  const version = versions.find(v => v.version === versionId) || (!project.current[output] ? versions[0] : undefined);
  const flow = catalog.workflows.find(item => item.output === output);

  useEffect(() => {
    if (!dirty) return;
    function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true; }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!keys.length) return <div className="lca-empty">
    <h3>{t("当前项目还没有成果", "No documents yet")}</h3>
    <Link href="/plan">{t("填写计划", "Plan a task")} →</Link>
  </div>;
  return <div className="lca-split workspace-split">
    <aside className="lca-stack">
      <label className="lca-field">{t("主文件", "Document")}
        <select value={output} disabled={dirty} onChange={e => { setOutput(e.target.value); setVersion(""); }}>
          {keys.map(key => <option value={key} key={key}>{key}.json</option>)}
        </select>
      </label>
      {project.current[output] && <button disabled={dirty} aria-pressed={!version} onClick={() => setVersion("")}>{t("当前工作稿", "Working copy")}</button>}
      <strong>{t("正式版本", "Saved versions")} · {versions.length}</strong>
      {versions.map(v => <button className="lca-version" key={v.version} disabled={dirty} aria-pressed={v.version === version?.version}
        onClick={() => setVersion(v.version)}>{v.version}<small>{localTime(v.created_at)}</small></button>)}
      {version && flow && (REVISION_LOCKED ? <>
        <button type="button" disabled title={revisionLockMessage(t)}>{t("从此版修订", "Revise this version")}</button>
        <small>{revisionLockMessage(t)}</small>
      </> : <Link href={"/plan?" + new URLSearchParams({ workflow: flow.id, base: version.version })}>{t("从此版修订", "Revise this version")} →</Link>)}
      {!dirty && <Link href="/runs">{t("返回运行详情", "Back to run")} →</Link>}
    </aside>
    <DataView key={JSON.stringify([output, version?.version])} project={{ ...project, current }} output={output} version={version} onDirty={setDirty}
      onSave={doc => setCurrent(old => ({ ...old, [output]: doc }))}/>
  </div>;
}

export default function ResultsPage() {
  const t = useText();
  return <Workspace title={t("项目成果", "Project results")} fixedHeight>{view => <Documents {...view}/>}</Workspace>;
}
