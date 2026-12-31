"use client";

import { useState, useEffect, useMemo } from "react";
import { Download, FilePenLine, Save } from "lucide-react";
import Link from "next/link";
import { JsonTreeView } from "../../components/results/json-tree-view";
import { basePath, message, Notice, request, send, useText, Workspace } from "../../components/workspace";
import { calculationCounts, itemDiffs, mappingPreview, metricSummary, modelPreview, readingChoices, resultRow, resultTables, reviewCoverage } from "../../lib/result-preview";
import { canRevise, canResume, localTime, REVISION_LOCKED, revisionLockMessage, reviseHref, type Project, type Catalog, type DocumentState, type Version } from "../../lib/workspace";

type Mapping = Extract<ReturnType<typeof mappingPreview>, { legacy: false }>;

// Keep large receipt archives and candidate lists out of the DOM until requested.
function JsonDetails({ label, value, tree = false, inline = false }: {
  label: string; value: unknown; tree?: boolean; inline?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const json = open ? JSON.stringify(value, null, 2) : "";
  return <details className={inline ? undefined : "lca-detail"} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{label}</summary>
    {open && <>{tree && <JsonTreeView text={json}/>}<pre>{json}</pre></>}
  </details>;
}

function AccountingCell({ decision }: { decision: Mapping["rows"][number] }) {
  const t = useText();
  const { status, basis, boundary } = decision;
  if (status === "inactive") return <small>{t("不计入", "Not included")}</small>;
  return <div className="lca-subtle">
    {status === "ready" ? <>
      <div><span className="badge badge-ok">{t("可计入", "Eligible")}</span></div>
      <strong>{decision.includedAmount}</strong>
    </> : <div><span className="badge badge-warn">{status === "draft" ? t("待交卷", "Draft")
      : status === "held" ? t("暂缓计入", "On hold") : t("清单未确认", "Unconfirmed")}</span></div>}
    <div>{basis === "same" ? t("同口径", "Same basis") : basis === "converted"
      ? t("已换算", "Converted") : t("计量待核", "Basis unknown")}</div>
    <div>{boundary === "clear" ? t("边界已核", "Boundary clear") : boundary === "overlap"
      ? t("边界重叠", "Overlap") : t("边界待核", "Boundary unknown")}</div>
    {decision.fulfillment && <div>{decision.fulfillment === "included" ? t("供方已覆盖", "Covered by provider")
      : decision.fulfillment === "separate" ? t("另行覆盖", "Covered separately") + " · " + decision.coveredBy
      : decision.fulfillment === "not_required" ? t("无需额外环节", "No additional service required")
      : decision.fulfillment === "missing" ? t("所需环节缺失", "Required service missing") : t("覆盖待核", "Coverage uncertain")}</div>}
    {decision.transport && <div>{decision.transport === "distinct" ? t("运输段已区分", "Distinct transport")
      : decision.transport === "unrelated" ? t("运输无关联", "Unrelated transport") : t("运输待核", "Transport pending")}</div>}
  </div>;
}

function InventoryTable({ data, mapping, model, historyPath, version }: {
  historyPath: string; version?: Version;
  data: DocumentState["data"]; mapping?: Mapping; model: ReturnType<typeof modelPreview>;
}) {
  const t = useText();
  const [limit, setLimit] = useState(50);
  const items = (data.data as { items?: unknown } | null)?.items;
  if (!Array.isArray(items) || !items.length) return null;
  const originals = new Map(version?.metadata?.sources?.map(s => [s.id, s.name]));
  function evidence(ref: string) {
    const [id] = ref.split("#", 1);
    const name = originals.get(id);
    if (!name) return <small>{ref}</small>;
    return <small>
      <a href={"/api/lca/" + historyPath + "/sources/" + encodeURIComponent(id)} download
        title={t("下载该版本的原件", "Download this version’s original file")}>{name}</a> · {ref}
    </small>;
  }
  const states: Record<string, string> = {
    known: t("已知", "Known"), unknown: t("未知", "Unknown"), not_applicable: t("不适用", "Not applicable"),
    matched: t("已匹配", "Matched"), proxy: t("代理过程", "Proxy"), pending: t("待核对", "Pending"),
    unmatched: t("未匹配", "Unmatched"), excluded: t("已排除", "Excluded"),
  };
  return <div className={mapping ? "lca-table mapping-table" : "lca-table"}>
    <table>
      <thead><tr>
        <th>{model ? t("工序 / 行 ID", "Process / row ID") : "ID"}</th><th>{t("流或清单引用", "Flow / inventory")}</th>
        <th>{mapping ? t("原始采用量与供方", "Source amount and provider") : t("数量或映射", "Quantity / mapping")}</th>
        {mapping && <th>{model ? t("供方计量与模型回读", "Provider amount and model readback") : t("可计入量", "Eligible amount")}</th>}
        <th>{t("状态与依据", "State and evidence")}</th>
      </tr></thead>
      <tbody>{items.slice(0, limit).map((item, index) => {
        const row = resultRow(item);
        const readings = readingChoices(item);
        const decision = mapping?.rows[index];
        const actual = model?.readback(item);
        return <tr key={index}>
          <td>{model && <div>{String(item?.process ?? "—")}</div>}{String(item?.id ?? index + 1)}</td>
          <td>{row.flow}{row.refs.filter(ref => !readings.choices.some(c => c.ref === ref)).map(ref => <div key={ref}>{evidence(ref)}</div>)}</td>
          <td>
            {row.amount !== "—" || !row.selected ? <div>{row.amount}</div> : null}
            {readings.choices.length > 0 && <details>
              <summary>{readings.selected
                ? t("采用", "Selected") + " " + readings.selected + " · " + (readings.by === "user" ? t("用户指定", "User") : t("智能体选择", "Agent"))
                : t("待定", "Pending")} · {t("查看全部来源", "All sources")} ({readings.choices.length})</summary>
              {readings.choices.map(c => <div key={c.id}>
                <strong>{c.id === readings.selected ? "✓ " : ""}{c.id}</strong> · {c.amount} · {evidence(c.ref)}
              </div>)}
              {readings.reason && <p>{readings.reason}</p>}
            </details>}
            {row.provider && <div>{row.provider}</div>}
            {row.selected && <small>{row.selected}</small>}
          </td>
          {decision && <td>
            <AccountingCell decision={decision}/>
            {actual && <JsonDetails inline label={t("回读", "Readback") + " #" + actual.exchange + " · " + actual.amount} value={actual.details}/>}
          </td>}
          <td>
            <strong>{Object.hasOwn(states, row.state) ? states[row.state] : row.state}</strong>
            {row.reason && <p>{row.reason}</p>}
            {decision && <>
              {decision.basisReason && <p>{t("计量依据", "Basis")} · {decision.basisReason}</p>}
              {decision.basisQuote && <p>{t("计量原文", "Basis excerpt")} · <q>{decision.basisQuote}</q></p>}
              {decision.boundaryReason && <p>{t("边界依据", "Boundary")} · {decision.boundaryReason}</p>}
              {decision.scopeQuote && <p>{t("覆盖原文", "Scope excerpt")} · <q>{decision.scopeQuote}</q></p>}
              {decision.related.length > 0 && <p>{t("关联行", "Related rows")} · {decision.related.join(", ")}</p>}
              {decision.formula && <p>{t("换算", "Conversion")} · {decision.formula}</p>}
              {decision.providerReceipt && <div><small>{t("查库回执", "Provider receipt")} · {decision.providerReceipt}</small></div>}
              {decision.calculationReceipts.map(id => <div key={id}><small>{t("计算回执", "Calculation receipt")} · {id}</small></div>)}
            </>}
            <JsonDetails label={t("查看依据", "Details")} value={item} inline/>
          </td>
        </tr>;
      })}</tbody>
    </table>
    {items.length > limit && <button onClick={() => setLimit(n => n + 50)}>{t("显示更多", "More rows")}</button>}
  </div>;
}

function RecordTables({ data }: { data: DocumentState["data"] }) {
  const t = useText();
  const [limit, setLimit] = useState(50);
  const metric = metricSummary(data);
  const labels: Record<string, string> = {
    inventory: t("环境流清单", "Inventory"), impacts: t("影响指标", "Impacts"),
    links: t("内部连接与环境流", "Internal links and elementary flows"),
    processes: t("过程", "Processes"), contributions: t("直接贡献", "Direct contributions"),
    scenarios: metric?.subtotal ? t("情景 · 仅限已覆盖项", "Scenarios · covered items only") : t("情景", "Scenarios"),
  };
  return <>
    {metric && <section className="lca-box lca-subtle">
      <strong>{metric.label} · {metric.subtotal ? t("已覆盖小计", "Covered subtotal") : t("总量", "Total")} · {metric.amount}</strong>
      {metric.missing.length > 0 && <p>{t("未计入", "Excluded")} · {metric.missing.join(", ")}</p>}
      {metric.remainder && <p>{t("未分解差额", "Unallocated")} · {metric.remainder}</p>}
    </section>}
    {resultTables(data, limit).map(({ key, columns, rows, total }) =>
    <section key={key} className="lca-stack">
      <strong>{Object.hasOwn(labels, key) ? labels[key] : key} · {total}</strong>
      <div className="lca-table"><table>
        <thead><tr>{columns.map(col => <th key={col}>{col}</th>)}</tr></thead>
        <tbody>{rows.map((cells, i) => <tr key={i}>{cells.map((cell, j) =>
          <td key={j}>{cell}</td>)}</tr>)}</tbody>
      </table></div>
      {total > limit && <button onClick={() => setLimit(n => n + 50)}>{t("显示更多", "More rows")}</button>}
    </section>
  )}</>;
}

function Reviews({ version }: { version: Version }) {
  const t = useText();
  const { entries, same, unreviewedReason } = reviewCoverage(version.reviews, version.unreviewed_reason);
  if (!entries.length) return <small>{t("本版无复核记录", "No review recorded for this version")}</small>;
  const verdicts = new Map([
    ["checked", t("已核对", "Checked")], ["disputed", t("有异议", "Disputed")],
    ["uncertain", t("待确认", "Uncertain")],
  ]);
  return <details className="lca-box">
    <summary>{t("复核记录", "Reviews")} · {entries.length}　{t("与终稿同版", "On final revision")} · {same}
      {same === 0 && <span className="badge badge-warn">{t("复核后有修改", "Edited after review")}</span>}
      {unreviewedReason && <span className="lca-subtle">{t("终稿未再复核的理由", "Reason for submitting without another review")} · {unreviewedReason}</span>}
    </summary>
    {entries.map((entry, i) => <div key={i}>
      <strong>{entry.actor} · {verdicts.get(entry.verdict) ?? entry.verdict}</strong>
      <p>{t("修订号", "Revision")} {entry.revision ?? "—"} · {entry.same ? t("终稿同版", "Final revision") : t("未确认同版", "Final revision unconfirmed")} · {
        entry.scope === "document" ? t("整稿", "Document") : entry.items.join(", ") || "—"}</p>
      <p>{entry.note}</p>
    </div>)}
  </details>;
}

function CalculationReceipts({ version }: { version: Version }) {
  const t = useText();
  const { adopted, supporting, unresolved } = calculationCounts(version);
  if (!adopted && !supporting && !unresolved) return null;
  return <div className="lca-actions">
    <small>{t("采用的计算回执", "Adopted calculations")} · {adopted}</small>
    {supporting > 0 && <small>{t("辅助计算回执", "Supporting calculations")} · {supporting}</small>}
    {unresolved > 0 && <span className="badge badge-warn">{t("未能归档的计算回执", "Unresolved calculations")} · {unresolved}</span>}
  </div>;
}

function DataView({ project, output, version, onDirty, onSave }: {
  project: Project; output: string; version?: Version; onDirty: (dirty: boolean) => void; onSave: (data: DocumentState) => void;
}) {
  const t = useText();
  const path = basePath(project);
  const historyPath = path + "/history/" + encodeURIComponent(output) + "/" + encodeURIComponent(version?.version || "");
  const [doc, setDoc] = useState<DocumentState | undefined>(version ? undefined : project.current[output]);
  const [parentDoc, setParentDoc] = useState<Record<string, unknown> | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const preview = useMemo(() => doc ? mappingPreview(doc.data, version) : null, [doc, version]);
  const mapping = preview && !preview.legacy ? preview : undefined;
  const model = useMemo(() => doc ? modelPreview(doc.data, version) : null, [doc, version]);
  const editable = !version && !preview?.legacy && project.run && (project.run.key || project.run.output) === output && canResume(project.run.status);
  useEffect(() => {
    if (!version) return;
    const controller = new AbortController();
    const { signal } = controller;
    request<DocumentState["data"]>(historyPath, { signal })
      .then(data => { if (!signal.aborted) setDoc({ revision: 0, data }); })
      .catch(err => { if (!signal.aborted) setError(message(err)); });
    return () => controller.abort();
  }, [historyPath, version]);
  useEffect(() => {
    if (!version?.parent) { setParentDoc(null); return; }
    const controller = new AbortController();
    const { signal } = controller;
    request<Record<string, unknown>>(
      path + "/history/" + encodeURIComponent(output) + "/" + encodeURIComponent(version.parent), { signal }
    ).then(data => { if (!signal.aborted) setParentDoc(data); })
      .catch(() => { if (!signal.aborted) setParentDoc(null); });
    return () => controller.abort();
  }, [output, path, version?.parent]);
  const diffs = parentDoc && doc ? itemDiffs(parentDoc, doc.data) : [];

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
  const json = () => JSON.stringify(doc.data, null, 2);
  const coverage: Record<string, string> = { complete: t("完整", "Complete"), partial: t("部分", "Partial"), no_data: t("无数据", "No data") };
  return <article className="lca-stack results-document">
    <header className="lca-bar">
      <h3>{output}.json · {version?.version ?? t("工作修订 ", "Draft revision ") + doc.revision}</h3>
      <div className="lca-actions">
        {editable && draft === null && <button onClick={() => change(json())}><FilePenLine size={15}/>{t("编辑工作稿", "Edit draft")}</button>}
        {version && <a className="lca-link" href={"/api/lca/" + historyPath + "/archive"} download><Download size={15}/>ZIP</a>}
        <button onClick={() => {
          const link = document.createElement("a");
          link.href = URL.createObjectURL(new Blob([json()], { type: "application/json" }));
          link.download = output + "-" + (version?.version || "draft") + ".json";
          link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        }}><Download size={15}/> JSON</button>
      </div>
    </header>
    <div className="lca-actions">
      <span className={"badge " + (version ? "badge-ok" : "badge-warn")}>
        {version ? t("已交付 · 只读", "Committed · read only") : t("当前工作稿", "Working copy")}
      </span>
      {preview && <code>{preview.type}</code>}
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
      {preview?.legacy && <p>{t("旧版映射只供查阅。已选供方没有可计入状态。", "Legacy mapping is read only. Eligibility was not recorded for selected providers.")}</p>}
      {model && <section className="lca-box lca-stack">
        <strong>{t("产品系统与基准计算", "Product system and baseline")}</strong>
        {model.built ? <>
          <div>{t("产品系统", "Product system")} · <code>{model.systemId}</code></div>
          <div>{t("前景工序", "Foreground processes")} · {model.processes}</div>
          <JsonDetails label={t("核对实际交换和连接", "Inspect exchanges and connections")} value={doc.data.product_system}/>
        </> : <div>{t("没有已归档的模型回读记录。", "No archived product system readback.")}</div>}
        {model.solved ? <div>{t("基准求解回执", "Baseline solve receipt")} · <code>{model.receiptId}</code></div>
          : <small>{t("尚无与该模型对应的基准求解回执。", "No matching baseline solve receipt.")}</small>}
      </section>}
      {mapping && <section className="lca-box lca-subtle">
        {mapping.reference && <div>
          <strong>{t("产出基准", "Reference output")} · {mapping.reference.name} · {mapping.reference.amount}</strong>
          {mapping.reference.ref && <div><small>{mapping.reference.ref}</small></div>}
        </div>}
        {version ? <div className="lca-actions">
          <strong>{t("可计入", "Eligible")} · {mapping.ready}</strong>
          {mapping.held > 0 && <span className="badge badge-warn">{t("暂缓或未确认", "Held or unconfirmed")} · {mapping.held}</span>}
          <small>{t("仅列入版本计量清单并与映射一致的行显示可计入量。", "Eligible amounts require a matching entry in the version manifest.")}</small>
        </div> : <p>{t("工作稿尚未交卷。正式交付后可核对计入量。", "Amounts can be confirmed after submission.")}</p>}
      </section>}
      {Array.isArray(doc.data.gaps) && doc.data.gaps.length > 0 && <div className="status-banner warn">
        <strong>{t("缺口", "Gaps")}</strong>
        {doc.data.gaps.map((gap, index) => <p key={index}>{String(gap)}</p>)}
      </div>}
      {Array.isArray(doc.data.evidence) && doc.data.evidence.length > 0 && <div className="lca-box">
        <strong>{t("查证依据", "Evidence checked")}</strong>
        {doc.data.evidence.map((evidence, index) => <p key={index}>{String(evidence)}</p>)}
      </div>}
      {version && <Reviews version={version}/>}
      {version && <CalculationReceipts version={version}/>}
      <InventoryTable data={doc.data} mapping={mapping} model={model} historyPath={historyPath} version={version}/>
      <RecordTables data={doc.data}/>
      {version?.parent && <section className="lca-stack">
        <strong>{t("相对父版的差异", "Changes from parent")} · {version.parent}</strong>
        <small>{t("差异只供阅读，不作为自动拒收条件。", "Differences are for reading. They are not an automatic rejection rule.")}</small>
        {!diffs.length ? <p>{t("条目前后值没有可见变化。", "No item amounts changed.")}</p> :
          <div className="lca-table"><table>
            <thead><tr>
              <th>ID</th><th>{t("名称", "Name")}</th><th>{t("变化", "Change")}</th>
              <th>{t("父版", "Parent")}</th><th>{t("本版", "This version")}</th><th>{t("依据", "Evidence")}</th>
            </tr></thead>
            <tbody>{diffs.map(row => <tr key={row.item_id}>
              <td>{row.item_id}</td><td>{row.label}</td>
              <td>{row.kind === "added" ? t("新增", "Added") : row.kind === "removed" ? t("删除", "Removed") : t("修改", "Changed")}</td>
              <td>{row.before}</td><td>{row.after}</td><td><small>{row.refs}</small></td>
            </tr>)}</tbody>
          </table></div>}
      </section>}
      {version && <JsonDetails label={t("版本记录与变更", "Version and changes")} value={version}/>}
      <JsonDetails label={t("完整 JSON", "Full JSON")} value={doc.data} tree/>
    </>}
  </article>;
}

function Documents({ catalog, project, setHold }: { catalog: Catalog; project: Project; setHold: (hold: boolean) => void }) {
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

  // Unsaved edits must not be discarded by an automatic switch to another run.
  useEffect(() => {
    setHold(dirty);
    return () => setHold(false);
  }, [dirty, setHold]);

  if (!keys.length) return <div className="lca-empty">
    <h3>{t("还没有成果", "No documents yet")}</h3>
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
      {version && flow && canRevise(output) && (REVISION_LOCKED ? <>
        <button type="button" disabled title={revisionLockMessage(t)}>{t("从此版修订", "Revise this version")}</button>
        <small>{revisionLockMessage(t)}</small>
      </> : <Link href={reviseHref(project.project_id, flow.id, version.version)}>{t("从此版修订", "Revise this version")} →</Link>)}
      {!dirty && <Link href="/runs">{t("返回运行详情", "Back to run")} →</Link>}
    </aside>
    <DataView key={JSON.stringify([project.project_id, output, version?.version])} project={{ ...project, current }} output={output} version={version} onDirty={setDirty}
      onSave={doc => setCurrent(old => ({ ...old, [output]: doc }))}/>
  </div>;
}

export default function ResultsPage() {
  const t = useText();
  return <Workspace title={t("成果", "Results")} fixedHeight>{view => <Documents key={view.project.project_id} {...view}/>}</Workspace>;
}
