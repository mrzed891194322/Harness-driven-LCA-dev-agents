"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, BookOpen, ChevronLeft, ClipboardList, Database, Eye, Play, Users, Workflow as WorkflowIcon } from "lucide-react";
import { Sources } from "../../components/sources";
import "../../components/plan/plan.css";
import { AgentOptions } from "../../components/plan/agent-options";
import { DatabaseField, useOpenLcaDatabase } from "../../components/plan/database-field";
import { PlanTemplateActions } from "../../components/plan/plan-template-actions";
import { basePath, message, Notice, NodePath, projectPath, request, Roles, send, useText, Workspace, type View } from "../../components/workspace";
import {
  activePlan, canResume, decidePanelTarget, draftKey, newPanelProjectId, hasStandardInput, inputChoices, localTime, planNodes, planTitle,
  restorePlan, REVISION_LOCKED, revisionLockMessage, selectedSourceIds, type PlanDraft,
  type Catalog, type Plan, type Preview, type Project, type Run, type Workflow,
} from "../../lib/workspace";

type Context = Pick<View, "project" | "catalog" | "pendingPanel" | "adopt">;

function Setup({ project, catalog, pendingPanel, adopt }: Context) {
  const t = useText();
  const query = new URLSearchParams(window.location.search);
  const [workflowId, setWorkflowId] = useState(query.get("workflow") || "");
  const initialTarget = catalog.workflows.find(item => item.id === query.get("workflow"));
  const initialBase = initialTarget && project.history[initialTarget.output]?.find(v => v.version === query.get("base"));
  const [storedMode, setMode] = useState<Plan["mode"]>(initialBase ? "revise" : "new");
  const [storedBase, setBase] = useState(initialBase?.version || "");
  const mode: Plan["mode"] = REVISION_LOCKED ? "new" : storedMode;
  const base = REVISION_LOCKED ? "" : storedBase;
  const [files, setFiles] = useState(project.sources);
  // Switching to a hidden panel project replaces the visible file list.
  const shownProject = useRef(project.project_id);
  useEffect(() => {
    if (shownProject.current === project.project_id) return;
    shownProject.current = project.project_id;
    setFiles(project.sources);
  }, [project]);
  const [busy, setBusy] = useState(false);
  const workflow = catalog.workflows.find(item => item.id === workflowId) || catalog.workflows[0];
  // Bookmarks from older builds can still point to a specific revision.
  if (REVISION_LOCKED && query.has("base")) return <div className="lca-stack">
    <p role="status">{revisionLockMessage(t)}</p>
    <Link href="/results">{t("查看历史版本", "View saved versions")} →</Link>
    <Link href="/plan">{t("新建任务", "Create a task")} →</Link>
  </div>;
  if (!workflow) return <Notice error={t("当前没有可用的节点。", "No nodes available.")} />;
  const versions = project.history[workflow.output] || [];
  const id = draftKey(workflow.id, mode, base);

  const settings = <aside className="lca-stack plan-settings" aria-label={t("任务设置", "Task settings")}>
      <fieldset className="lca-stack" disabled={busy}>
        <label className="lca-field"><span className="plan-task-label"><WorkflowIcon size={16} aria-hidden="true"/>{t("任务类型", "Task type")}</span>
          <select value={workflow.id} onChange={e => { setWorkflowId(e.target.value); setMode("new"); setBase(""); }}>
            {catalog.workflows.map(item => <option key={item.id} value={item.id}>{planTitle(item)}</option>)}
          </select>
        </label>
        <p>{workflow.description}</p>
        <div className="plan-mode" data-mode={mode} role="radiogroup" aria-label={t("任务模式", "Mode")}>
          <span className="plan-mode-thumb"/>
          <button type="button" role="radio" aria-checked={mode === "new"} onClick={() => { setMode("new"); setBase(""); }}>
            {t("新建", "Create")}
          </button>
          <button type="button" role="radio" aria-checked={mode === "revise"} disabled={REVISION_LOCKED}
            title={REVISION_LOCKED ? revisionLockMessage(t) : undefined}
            onClick={() => {
              if (REVISION_LOCKED) return;
              setMode("revise"); setBase(versions[0]?.version ?? "");
            }}>{t("修订", "Revise")}</button>
        </div>
        {REVISION_LOCKED && <small>{revisionLockMessage(t)}</small>}
        {mode === "revise" && <label className="lca-field">{t("修订起点", "Baseline")}
          <select value={base} onChange={e => setBase(e.target.value)}>
            {!base && <option value="">{t("尚无正式版本", "No versions saved")}</option>}
            {versions.map(v => <option key={v.version} value={v.version}>{v.version}</option>)}
          </select>
        </label>}
      </fieldset>
      {project.run && <Link href="/runs">{t("查看最近运行", "View latest run")} →</Link>}
    </aside>;

  return <div className="plan-layout">
    {mode === "revise" && !base ?
      <div className="lca-split plan-editor plan-split">
        {settings}
        <p>{t("请先保存一个正式版本，或使用新建模式。", "Save a version before revising, or create a new document.")}</p>
      </div> :
      <PlanEditor key={id} storageId={id} project={{ ...project, sources: files }} catalog={catalog} workflow={workflow}
        pendingPanel={pendingPanel} adopt={adopt}
        mode={mode} base={base} setFiles={setFiles} busy={busy} setBusy={setBusy} settings={settings} />}
  </div>;
}

type EditorProps = Context & {
  storageId: string; mode: Plan["mode"]; base: string; workflow: Workflow;
  setFiles: (files: Project["sources"]) => void; busy: boolean; setBusy: (busy: boolean) => void; settings: ReactNode;
  pendingPanel: string | null; adopt: View["adopt"];
};

function PlanEditor({ settings, storageId, mode, base, project, catalog, workflow, setFiles, busy, setBusy, pendingPanel, adopt }: EditorProps) {
  const t = useText();
  const router = useRouter();
  const [plan, setPlan] = useState(() => {
    let raw: string | null = null;
    try { raw = localStorage.getItem(storageId); } catch { /* local storage unavailable */ }
    const draft = restorePlan(workflow, mode, base, raw);
    draft.source_ids = selectedSourceIds(project.sources, draft);
    return draft;
  });
  const [step, setStep] = useState(0);
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [draftError, setDraftError] = useState("");
  const nodes = planNodes(catalog, workflow);
  const path = basePath(project);
  const usesDatabase = workflow.inventory && workflow.fields.some(field => field.id === "database");
  const connection = useOpenLcaDatabase(usesDatabase);
  const [baselineReady, setBaselineReady] = useState(!base);
  const databaseEdited = useRef(false);
  const latestPlan = useRef(plan);
  latestPlan.current = plan;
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
    }).catch(err => { if (!signal.aborted) setError(message(err)); })
      .finally(() => { if (!signal.aborted) setBaselineReady(true); });
    return () => controller.abort();
  }, [base, path, workflow]);

  const labels = [t("计划", "Plan"), t("输入资料", "Inputs"), t("智能体设置", "Agents"), t("确认并运行", "Review")];
  const icons = [BookOpen, Database, Users, Eye];
  const mapping = workflow.inventory;
  const kindLabels = {
    sources: t("直接使用资料", "Use sources directly"),
    standard: t("复用标准清单", "Reuse standard inventory"),
  };
  const versions = mapping ? project.history.foreground ?? [] : [];
  const selected = plan.inventory ? "version/" + plan.inventory : plan.primaryId ? "file/" + plan.primaryId : "";
  const choices = inputChoices(workflow);

  function update(patch: Partial<PlanDraft>, files = project.sources) {
    const next = { ...plan, ...patch };
    next.source_ids = selectedSourceIds(files, next);
    setPreview(undefined); setError(""); setPlan(next);
    try { localStorage.setItem(storageId, JSON.stringify({ ...next, inputVersion: 2 })); setDraftError(""); }
    catch { setDraftError(t("浏览器未能保存草稿。切换前请复制计划。", "Local save failed. Copy the plan before switching.")); }
  }

  const connectedDatabase = connection.status === "ok" ? connection.database : "";
  useEffect(() => {
    if (!usesDatabase || !baselineReady || busy || !connectedDatabase || databaseEdited.current) return;
    const current = latestPlan.current;
    if (current.fields.database?.trim()) return;
    const next = { ...current, fields: { ...current.fields, database: connectedDatabase } };
    latestPlan.current = next;
    setPlan(next);
    setPreview(undefined);
    try { localStorage.setItem(storageId, JSON.stringify({ ...next, inputVersion: 2 })); setDraftError(""); }
    catch { setDraftError(t("浏览器未能保存草稿。切换前请复制计划。", "Local save failed. Copy the plan before switching.")); }
  }, [usesDatabase, baselineReady, busy, connectedDatabase, storageId, plan]);

  // Hidden panel projects already created during this visit, so a later upload or
  // start in the same visit reuses them instead of creating another empty one.
  const created = useRef<string | null>(null);
  const known = useRef(new Set<string>(catalog.projects));

  /**
   * Where an upload or a new task goes. Reuse the current project when it is an
   * unstarted panel project; otherwise create a hidden panel-YYYYMMDD-HHMMSS project
   * so batch cases and their resume entry are never touched.
   */
  async function panelTarget(usesSavedInventory = false, show = true): Promise<Project> {
    const decision = decidePanelTarget({
      current: { project_id: project.project_id, run: project.run },
      pending: created.current ?? pendingPanel,
      usesSavedInventory,
    });
    if ("reuse" in decision) {
      if (decision.reuse === project.project_id) return project;
      const reused = await request<Project>(projectPath(decision.reuse));
      // A pending project that has since run is no longer reusable.
      if (!reused.run) {
        if (show) { adopt(reused, reused.project_id); setFiles(reused.sources); }
        return reused;
      }
      created.current = null;
    }
    const fresh = await request<Catalog>("catalog");
    for (const id of fresh.projects) known.current.add(id);
    const id = newPanelProjectId(known.current);
    known.current.add(id);
    // Reading a project creates its directory when it does not exist yet.
    const target = await request<Project>(projectPath(id));
    created.current = id;
    if (show) { adopt(target, id); setFiles(target.sources); }
    return target;
  }

  async function resolve(start = false) {
    if (busy || (start && !preview)) return;
    setError(""); setBusy(true);
    try {
      // Preview and start both run in the hidden panel project chosen for this task.
      const target = await panelTarget(plan.input_kind === "standard" && !!plan.inventory);
      const targetPath = basePath(target);
      // Send only the sources in this preview, even when every file was selected.
      const currentProject = await request<Project>(targetPath);
      const sourceIds = selectedSourceIds(currentProject.sources, plan);
      setFiles(currentProject.sources);
      if (start && JSON.stringify(sourceIds) !== JSON.stringify(plan.source_ids)) {
        setPlan(prev => ({ ...prev, source_ids: sourceIds }));
        throw new Error(t("输入资料已变化，请重新预览。", "Input files changed. Preview the task again."));
      }
      const current = { ...plan, source_ids: sourceIds };
      if (!hasStandardInput(current, currentProject.history.foreground ?? [])) {
        setStep(1);
        throw new Error(mapping
          ? t("请选择一份标准 JSON 或已交付的前景清单。", "Choose a standard JSON file or a saved foreground inventory.")
          : t("请选择一份标准 JSON 作为主清单。", "Choose a standard JSON file as the primary inventory."));
      }
      const body = activePlan(current, workflow, nodes);
      if (REVISION_LOCKED) {
        body.mode = "new";
        delete body.base;
      }
      if (!start) setPlan(prev => ({ ...prev, source_ids: sourceIds }));
      if (start) {
        const latest = await request<Run | null>(targetPath + "/run");
        if (latest && canResume(latest.status) && !window.confirm(t(
          "有未交付的任务。新运行会替换续跑入口，同一主文件的未交稿将另存为检查点。确定开始新运行？",
          "A task is paused. Starting replaces its resume action and checkpoints any draft for the same document. Start a new run?"
        ))) return;
        await send(targetPath + "/start", { ...body, token: preview!.token });
        router.push("/runs");
      } else {
        setStep(3); setPreview(undefined);
        setPreview(await send<Preview>(targetPath + "/preview", body));
      }
    } catch (err) {
      setPreview(undefined); setError(message(err));
    } finally { setBusy(false); }
  }

  return <div className="lca-stack plan-editor">
    <div className="plan-pager plan-restored-pager">
      <button type="button" className="plan-pager-prev" disabled={!step || busy} onClick={() => { setStep(step - 1); setError(""); }}><ChevronLeft size={16} aria-hidden="true"/>{t("上一步", "Back")}</button>
    <nav className="plan-tabs" aria-label={t("任务设置", "Plan sections")}>
      {labels.map((label, index) => {
        const Icon = icons[index];
        return <button type="button" key={index} disabled={busy} aria-pressed={step === index}
          onClick={() => { if (index === 3) void resolve(); else { setStep(index); setError(""); } }}>
          <Icon size={16}/>{label}{index === 1 && <em>{plan.source_ids.length}</em>}
        </button>;
      })}
    </nav>
      <div className="lca-actions">
        {step < 2 && <button type="button" disabled={busy} onClick={() => setStep(step + 1)}>{t("下一步", "Next")} <ArrowRight size={15}/></button>}
        {step === 3 && preview ?
          <button className="primary" disabled={busy} onClick={() => void resolve(true)}><Play size={15}/>{t("开始运行", "Start")}</button>
          : <button className="primary" disabled={busy} onClick={() => void resolve()}><Eye size={15}/>{t("预览任务", "Preview task")}</button>}
      </div>
    </div>
    <Notice error={draftError}/>
    <Notice error={error}/>
    <fieldset data-step={step} className={step === 0 ? "lca-split plan-split" : "lca-stack"} disabled={busy}>
      {step === 0 && settings}
      <div className={step === 0 ? "lca-stack plan-content" : "plan-content-full"}>
      {step === 0 &&
        <div className="lca-path plan-details-heading" role="heading" aria-level={3}><ClipboardList size={16} aria-hidden="true"/>{t("计划细节", "Plan details")}</div>}
      {step === 0 && <>
        <div className="lca-fields">
          {workflow.fields.map(field => usesDatabase && field.id === "database" ?
            <DatabaseField key={field.id} field={field} value={plan.fields[field.id] ?? ""} connection={connection}
              onChange={value => {
                databaseEdited.current = true;
                update({ fields: { ...plan.fields, [field.id]: value } });
              }}/> :
            <label className="lca-field" key={field.id}>
              {field.label}{field.required ? " *" : ""}
              {field.options ?
                <select required={field.required} value={plan.fields[field.id] ?? ""}
                  onChange={e => update({ fields: { ...plan.fields, [field.id]: e.target.value } })}>
                  <option value="">{field.placeholder || "—"}</option>
                  {Object.entries(field.options).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select> :
                <input type="text" placeholder={field.placeholder} required={field.required} value={plan.fields[field.id] ?? ""}
                  onChange={e => update({ fields: { ...plan.fields, [field.id]: e.target.value } })}/>}
            </label>)}
        </div>
        <label className="lca-field">{mode === "revise" ? t("本次修改与保留范围", "Revision goals and scope") : t("研究计划与补充要求", "Study plan and instructions")}
          <textarea rows={6} value={plan.notes} onChange={e => update({ notes: e.target.value })}
            placeholder={t("可粘贴完整研究计划，注明计算口径、边界、不确定性与交付要求。", "Paste study notes, scope, uncertainties or deliverable requirements.")}/>
        </label>
      </>}
      <div className="plan-input-panel" hidden={step !== 1}>
        <div className="lca-actions plan-input-options">
          {choices.map(kind => <button key={kind} type="button" aria-pressed={plan.input_kind === kind}
            onClick={() => {
              if (kind !== plan.input_kind) update({ input_kind: kind, inventory: undefined, primaryId: undefined });
            }}>{kindLabels[kind]}</button>)}
          {plan.input_kind === "standard" ? <label className="plan-inventory-picker">
            {t("前景清单来源", "Foreground inventory")}
            <select value={selected} onChange={event => {
              const value = event.target.value;
              update({
                inventory: value.startsWith("version/") ? value.slice(8) : undefined,
                primaryId: value.startsWith("file/") ? value.slice(5) : undefined,
              });
            }}>
              <option value="">{t("请选择主清单", "Select a primary inventory")}</option>
              {versions.length > 0 && <optgroup label={t("项目内已交付的前景清单", "Saved foreground inventories")}>
                {versions.map(v => <option key={v.version} value={"version/" + v.version}>{v.version} · {localTime(v.created_at)}</option>)}
              </optgroup>}
              {project.sources.length > 0 && <optgroup label={t("已上传文件（请选择标准 JSON）", "Uploaded files (choose standard JSON)")}>
                {project.sources.map(file => <option key={file.id} value={"file/" + file.id}>{file.name} · {file.id}</option>)}
              </optgroup>}
            </select>
          </label> : <small>{t("本次仅由目标节点读取所选资料，可混合使用个人表格、文献和文本。", "The target node reads your selected files directly. You can combine spreadsheets, papers and text.")}</small>}
        </div>
        <Sources path={path} files={project.sources} primaryId={plan.primaryId} onBusy={setBusy}
          preparePath={async () => basePath(await panelTarget(false, false))}
          standard={plan.input_kind === "standard"} selectedIds={plan.source_ids}
          onSelect={ids => update({ source_ids: ids, all_sources: ids.length === project.sources.length })}
          onUpload={async (added, uploadedTo) => {
            // Show the hidden panel project only after its files are stored, so the
            // file list is not reset to the empty project while the upload finishes.
            if (uploadedTo !== path) {
              const stored = await request<Project>(uploadedTo).catch(() => null);
              if (stored) adopt(stored, stored.project_id);
            }
            // Files uploaded into a fresh panel project start a new selection there.
            const before = uploadedTo === path ? project.sources : [];
            const kept = uploadedTo === path ? plan.source_ids : [];
            const all = [...new Map([...before, ...added].map(file => [file.id, file])).values()];
            setFiles(all);
            update({
              source_ids: [...kept, ...added.map(file => file.id)],
              ...(uploadedTo === path ? {} : { primaryId: undefined }),
            }, all);
          }}
          onAnnotate={saved => {
            setFiles(project.sources.map(file => file.id === saved.id ? saved : file));
            setPreview(undefined);
          }}/>
      </div>
      {step === 2 && <AgentOptions plan={plan} nodes={nodes} update={update}/>}
      {step === 3 && preview && <>
        <NodePath nodes={preview.nodes.map(node => node.title || node.id)} />
        <dl className="lca-data">
          <dt>{t("主文件", "Output")}</dt><dd>{preview.output}</dd>
          <dt>{t("起点", "Input")}</dt><dd>{kindLabels[plan.input_kind]} {plan.base}</dd>
          {plan.input_kind === "standard" && <>
            <dt>{t("主清单", "Primary inventory")}</dt>
            <dd>{plan.inventory ?? project.sources.find(file => file.id === plan.primaryId)?.name} {plan.primaryId}</dd>
          </>}
          <dt>{t("本次资料", "Selected files")}</dt>
          <dd>{plan.source_ids.length ? plan.source_ids.map(id => {
            const file = project.sources.find(source => source.id === id);
            return <div key={id}>{file?.name} <small>{id}</small>{file?.note && <p>{file.note}</p>}</div>;
          }) : "—"}</dd>
          {workflow.fields.map(({ id, label, options, placeholder }) => <div className="lca-pair" key={id}>
            <dt>{label}</dt><dd>{options ? options[plan.fields[id]] || placeholder || "—" : plan.fields[id] || "—"}</dd>
          </div>)}
          {plan.notes && <><dt>{t("要求", "Instructions")}</dt><dd>{plan.notes}</dd></>}
        </dl>
        <p>{t("展开角色查看本次提示词、联系人和实际权限。", "Expand a role to inspect its prompt, contacts and permissions.")}</p>
        {preview.nodes.map(node => <Roles node={node} key={node.id} preview />)}
      </>}
      </div>
      {step === 0 && <>
        <PlanTemplateActions workflow={workflow} mode={mode} onError={setError} onBusy={setBusy}
          onImport={imported => {
            const current = latestPlan.current;
            const fields = { ...current.fields, ...imported.fields };
            if (usesDatabase && Object.hasOwn(imported.fields, "database")) {
              databaseEdited.current = false;
              if (!fields.database && connectedDatabase) fields.database = connectedDatabase;
            }
            update({ ...current, fields, ...(imported.notes !== undefined ? { notes: imported.notes } : {}) });
          }}/>
      </>}
    </fieldset>
  </div>;
}

export default function PlanPage() {
  const t = useText();
  return <Workspace title={t("LCA 计划", "LCA plan")} titleIcon={<ClipboardList className="plan-title-icon" size={20} strokeWidth={1.75} aria-hidden="true"/>} fixedHeight>{view => <Setup {...view}/>}</Workspace>;
}
