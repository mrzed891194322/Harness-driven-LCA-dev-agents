"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowRight, BookOpen, Database, Eye, Play, Users } from "lucide-react";
import { Sources } from "../../components/sources";
import { AgentOptions } from "../../components/plan/agent-options";
import { basePath, message, Notice, NodePath, request, Roles, send, useText, Workspace } from "../../components/workspace";
import {
  activePlan, canResume, draftKey, initialPlan, inputChoices, planNodes,
  type Catalog, type Plan, type Preview, type Project, type Run, type Workflow,
} from "../../lib/workspace";

type Context = { project: Project; catalog: Catalog };

function Setup({ project, catalog }: Context) {
  const t = useText();
  const query = new URLSearchParams(window.location.search);
  const [workflowId, setWorkflowId] = useState(query.get("workflow") || "");
  const initialTarget = catalog.workflows.find(item => item.id === query.get("workflow"));
  const initialBase = initialTarget && project.history[initialTarget.output]?.find(v => v.version === query.get("base"));
  const [mode, setMode] = useState<Plan["mode"]>(initialBase ? "revise" : "new");
  const [base, setBase] = useState(initialBase?.version || "");
  const [files, setFiles] = useState(project.sources);
  const [busy, setBusy] = useState(false);
  const workflow = catalog.workflows.find(item => item.id === workflowId) || catalog.workflows[0];
  if (!workflow) return <Notice error={t("当前没有可用的工作流。", "No workflows available.")} />;
  const versions = project.history[workflow.output] || [];
  const externalBase = !workflow.inventory && workflow.prepare;
  const id = draftKey(project.project_id, workflow.id, mode, base);

  return <div className="lca-split">
    <aside className="lca-stack">
      <fieldset className="lca-stack" disabled={busy}>
        <label className="lca-field">{t("工作流", "Workflow")}
          <select value={workflow.id} onChange={e => { setWorkflowId(e.target.value); setMode("new"); setBase(""); }}>
            {catalog.workflows.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select>
        </label>
        <div className="plan-mode" data-mode={mode} role="radiogroup" aria-label={t("任务模式", "Mode")}>
          <span className="plan-mode-thumb"/>
          <button type="button" role="radio" aria-checked={mode === "new"} onClick={() => { setMode("new"); setBase(""); }}>
            {t("新建", "Create")}
          </button>
          <button type="button" role="radio" aria-checked={mode === "revise"} onClick={() => {
            setMode("revise"); setBase(versions[0]?.version ?? "");
          }}>{t("修订", "Revise")}</button>
        </div>
        {mode === "revise" && <label className="lca-field">{t("修订起点", "Baseline")}
          <select value={base} onChange={e => setBase(e.target.value)}>
            {!base && !externalBase && <option value="">{t("尚无正式版本", "No versions saved")}</option>}
            {externalBase && <option value="">{t("外部资料", "External data")}</option>}
            {versions.map(v => <option key={v.version} value={v.version}>{v.version}</option>)}
          </select>
        </label>}
      </fieldset>
      <p>{workflow.description}</p>
      <div className="lca-subtle">{t("交付目标", "Deliverable")}<code>current/{workflow.output}.json</code></div>
      {project.run && <Link href="/runs">{t("查看最近运行", "View latest run")} →</Link>}
    </aside>
    {mode === "revise" && !base && !externalBase ?
      <p>{t("请先保存一个正式版本，或使用新建模式。", "Save a version before revising, or create a new document.")}</p> :
      <PlanEditor key={id} storageId={id} project={{ ...project, sources: files }} catalog={catalog} workflow={workflow}
        mode={mode} base={base} setFiles={setFiles} busy={busy} setBusy={setBusy} />}
  </div>;
}

type EditorProps = Context & {
  storageId: string; mode: Plan["mode"]; base: string; workflow: Workflow;
  setFiles: (files: Project["sources"]) => void; busy: boolean; setBusy: (busy: boolean) => void;
};

function PlanEditor({ storageId, mode, base, project, catalog, workflow, setFiles, busy, setBusy }: EditorProps) {
  const t = useText();
  const router = useRouter();
  const [plan, setPlan] = useState(() => {
    let saved: Partial<Plan> = {};
    try { saved = JSON.parse(localStorage.getItem(storageId) || "{}") ?? {}; } catch { /* start with an empty plan */ }
    const draft = initialPlan(workflow, mode, base, saved);
    draft.source_ids = draft.source_ids.filter(id => project.sources.some(file => file.id === id));
    return draft;
  });
  const [step, setStep] = useState(0);
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [draftError, setDraftError] = useState("");
  const nodes = planNodes(catalog, workflow, plan);
  const path = basePath(project);
  useEffect(() => {
    if (!base) return;
    const controller = new AbortController();
    const { signal } = controller;
    // Only reuse explicit, same-named study fields. A late response must not replace edits.
    request<{ context?: Record<string, unknown> }>(
      path + "/history/" + encodeURIComponent(workflow.output) + "/" + encodeURIComponent(base), { signal }
    ).then(({ context }) => {
      if (signal.aborted || !context) return;
      const inherited = Object.fromEntries(workflow.fields.flatMap(({ id }) =>
        typeof context[id] === "string" ? [[id, context[id]]] : []));
      setPlan(prev => ({ ...prev, fields: { ...inherited, ...prev.fields } }));
      setPreview(undefined);
    }).catch(err => { if (!signal.aborted) setError(message(err)); });
    return () => controller.abort();
  }, [base, path, workflow]);

  const labels = [t("计划", "Plan"), t("输入资料", "Inputs"), t("角色", "Agents"), t("确认并运行", "Review")];
  const icons = [BookOpen, Database, Users, Eye];
  const kinds = inputChoices(workflow, mode, base);
  const mapping = workflow.inventory;
  const kindLabels = {
    sources: t("原始资料，作为研究证据", "Source material as evidence"),
    external: t("外部数据，先转换为标准清单", "External data to normalize"),
    standard: mapping ? t("标准前景清单或已交付版本", "Standard JSON or a saved inventory")
      : base ? t("修订选定版本，可附加证据", "Revise the baseline with optional evidence")
      : t("上传标准清单 JSON", "Upload standard inventory JSON"),
  };

  function update(patch: Partial<Plan>) {
    const next = { ...plan, ...patch };
    setPreview(undefined); setError(""); setPlan(next);
    try { localStorage.setItem(storageId, JSON.stringify(next)); setDraftError(""); }
    catch { setDraftError(t("浏览器未能保存草稿。切换前请复制计划。", "Local save failed. Copy the plan before switching.")); }
  }

  async function resolve(start = false) {
    if (busy || (start && !preview)) return;
    setError(""); setBusy(true);
    const body = activePlan(plan, workflow, nodes);
    try {
      if (start) {
        const latest = await request<Run | null>(path + "/run");
        if (latest && canResume(latest.status) && !window.confirm(t(
          "本项目有未交付的任务。新运行会替换续跑入口，同一主文件的未交稿将另存为检查点。确定开始新运行？",
          "A task is paused. Starting replaces its resume action and checkpoints any draft for the same document. Start a new run?"
        ))) return;
        await send(path + "/start", { ...body, token: preview!.token });
        router.push("/runs");
      } else {
        setStep(3); setPreview(undefined);
        setPreview(await send<Preview>(path + "/preview", body));
      }
    } catch (err) {
      setPreview(undefined); setError(message(err));
    } finally { setBusy(false); }
  }

  return <div className="lca-stack">
    <nav className="plan-tabs" aria-label={t("任务设置", "Plan sections")}>
      {labels.map((label, index) => {
        const Icon = icons[index];
        return <button type="button" key={index} disabled={busy} aria-pressed={step === index}
          onClick={() => { if (index === 3) void resolve(); else { setStep(index); setError(""); } }}>
          <Icon size={16}/>{label}{index === 1 && <em>{plan.source_ids.length}</em>}
        </button>;
      })}
    </nav>
    <Notice error={draftError}/>
    <Notice error={error}/>
    <fieldset className="lca-stack" disabled={busy}>
      {step < 2 && <>
        <label className="lca-field">{t("输入用途", "Input purpose")}
          <select value={plan.input_kind} onChange={e => update({ input_kind: e.target.value as Plan["input_kind"] })}>
            {kinds.map(kind => <option value={kind} key={kind}>{kindLabels[kind]}</option>)}
          </select>
        </label>
        {mapping && plan.input_kind === "standard" && <label className="lca-field">{t("前景清单版本", "Inventory version")}
          <select value={plan.inventory || ""} onChange={e => update({ inventory: e.target.value })}>
            <option value="">{t("上传标准 JSON 或选择已交付版本", "Upload JSON or choose saved inventory")}</option>
            {(project.history.foreground ?? []).map(v => <option key={v.version}>{v.version}</option>)}
          </select>
        </label>}
        <NodePath nodes={nodes.map(node => node.title || node.id)}/>
      </>}
      {step === 0 && <>
        <div className="lca-fields">
          {workflow.fields.map(field => <label className="lca-field" key={field.id}>
            {field.label}{field.required ? " *" : ""}
            <input type="text" placeholder={field.placeholder} required={field.required} value={plan.fields[field.id] ?? ""}
              onChange={e => update({ fields: { ...plan.fields, [field.id]: e.target.value } })}/>
          </label>)}
        </div>
        <label className="lca-field">{mode === "revise" ? t("本次修改与保留范围", "Revision goals and scope") : t("研究计划与补充要求", "Study plan and instructions")}
          <textarea rows={6} value={plan.notes} onChange={e => update({ notes: e.target.value })}
            placeholder={t("可粘贴完整研究计划，注明计算口径、边界、不确定性与交付要求。", "Paste study notes, scope, uncertainties or deliverable requirements.")}/>
        </label>
        <small>{t("草稿按项目、工作流、模式和起点保存在当前浏览器。", "Drafts are stored on this browser by project, workflow, mode and baseline.")}</small>
      </>}
      <div hidden={step !== 1}>
        <Sources path={path} files={project.sources} selected={plan.source_ids} onBusy={setBusy}
          primary={plan.input_kind === "standard" && (mapping ? !plan.inventory : !base)}
          onChange={(ids, added) => {
            const all = [...project.sources, ...added];
            setFiles([...new Map(all.map(file => [file.id, file])).values()]);
            update({ source_ids: ids });
          }}/>
      </div>
      {step === 2 && <AgentOptions plan={plan} nodes={nodes} update={update}/>}
      {step === 3 && preview && <>
        <NodePath nodes={preview.nodes.map(node => node.title || node.id)} />
        <dl className="lca-data">
          <dt>{t("主文件", "Output")}</dt><dd>{preview.output}</dd>
          <dt>{t("起点", "Input")}</dt><dd>{kindLabels[plan.input_kind]} {plan.base} {mapping && plan.input_kind === "standard" && plan.inventory}</dd>
          <dt>{t("资料", "Sources")}</dt>
          <dd>{plan.source_ids.map(id => project.sources.find(file => file.id === id)?.name).join(" · ") || "—"}</dd>
          {workflow.fields.map(({ id, label }) => <div className="lca-pair" key={id}><dt>{label}</dt><dd>{plan.fields[id] || "—"}</dd></div>)}
          {plan.notes && <><dt>{t("要求", "Instructions")}</dt><dd>{plan.notes}</dd></>}
        </dl>
        <p>{t("展开角色查看本次提示词、联系人和实际权限。", "Expand a role to inspect its prompt, contacts and permissions.")}</p>
        {preview.nodes.map(node => <Roles node={node} key={node.id} />)}
      </>}
    </fieldset>
    <div className="lca-bar">
      <button type="button" disabled={!step || busy} onClick={() => { setStep(step - 1); setError(""); }}>{t("上一步", "Back")}</button>
      <div className="lca-actions">
        {step < 2 && <button type="button" disabled={busy} onClick={() => setStep(step + 1)}>{t("下一步", "Next")} <ArrowRight size={15}/></button>}
        {step === 3 && preview ?
          <button className="primary" disabled={busy} onClick={() => void resolve(true)}><Play size={15}/>{t("开始运行", "Start")}</button>
          : <button className="primary" disabled={busy} onClick={() => void resolve()}><Eye size={15}/>{t("预览任务", "Preview task")}</button>}
      </div>
    </div>
  </div>;
}

export default function PlanPage() {
  const t = useText();
  return <Workspace title={t("LCA 计划", "LCA plan")}>{view => <Setup {...view}/>}</Workspace>;
}
