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
import { parentItems } from "../../lib/result-preview";
import {
  activePlan, canResume, canRevise, decidePanelTarget, draftKey, newPanelProjectId, planNodes, planTitle, projectLabel,
  restorePlan, REVISION_LOCKED, revisionLockMessage, selectedSourceIds, type ItemRevision, type PlanDraft,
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
  const [projectError, setProjectError] = useState("");
  const [projectName, setProjectName] = useState(() => {
    try { return localStorage.getItem("lca.plan.projectName") || project.name || ""; }
    catch { return project.name || ""; }
  });
  const [projectNames, setProjectNames] = useState(catalog.project_names ?? {});
  const [listedProjects, setListedProjects] = useState(catalog.projects);
  useEffect(() => {
    setProjectNames(catalog.project_names ?? {});
    setListedProjects(catalog.projects);
  }, [catalog]);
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
  if ((REVISION_LOCKED || !initialBase) && query.has("base")) return <div className="lca-stack">
    <p role="status">{REVISION_LOCKED ? revisionLockMessage(t) : t("找不到指定父版，请重新选择。", "Select an available parent version.")}</p>
    <Link href="/results">{t("查看历史版本", "View saved versions")} →</Link>
    <Link href="/plan">{t("新建任务", "Create a task")} →</Link>
  </div>;
  if (!workflow) return <Notice error={t("当前没有可用的节点。", "No nodes available.")} />;
  const versions = project.history[workflow.output] || [];
  const id = draftKey(workflow.id, mode, base, mode === "revise" ? project.project_id : "");
  const revisable = canRevise(workflow.output);

  async function pickProject(pid: string) {
    setProjectError("");
    try {
      const next = await request<Project>(projectPath(pid));
      adopt(next, null);
      setFiles(next.sources);
      const saved = next.history[workflow.output] || [];
      setBase(saved.find(v => v.version === storedBase)?.version || saved[0]?.version || "");
    } catch (err) { setProjectError(message(err)); }
  }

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
          <button type="button" role="radio" aria-checked={mode === "revise"} disabled={REVISION_LOCKED || !revisable}
            title={REVISION_LOCKED ? revisionLockMessage(t) : undefined}
            onClick={() => {
              if (REVISION_LOCKED) return;
              setMode("revise"); setBase(versions[0]?.version ?? "");
            }}>{t("修订", "Revise")}</button>
        </div>
        {REVISION_LOCKED && <small>{revisionLockMessage(t)}</small>}
        {mode === "revise" && <>
          <label className="lca-field">{t("项目", "Project")}
            <select value={project.project_id} onChange={e => void pickProject(e.target.value)}>
              {!listedProjects.includes(project.project_id) && <option value={project.project_id}>{projectLabel(project.project_id, projectNames, project.name)}</option>}
              {listedProjects.map(pid => <option key={pid} value={pid}>{projectLabel(pid, projectNames)}</option>)}
            </select>
          </label>
          {projectError && <small role="alert">{projectError}</small>}
          <label className="lca-field">{t("修订起点", "Baseline")}
            <select value={base} onChange={e => setBase(e.target.value)}>
              {!base && <option value="">{t("尚无正式版本", "No versions saved")}</option>}
              {versions.map(v => <option key={v.version} value={v.version}>{v.version}</option>)}
            </select>
          </label>
        </>}
        {mode === "new" && <label className="lca-field">{t("项目名称", "Project name")}
          <input type="text" maxLength={100} value={projectName}
            placeholder={t("给这次研究起个名字", "Name this study")}
            onChange={e => {
              const next = e.target.value;
              setProjectName(next);
              try { localStorage.setItem("lca.plan.projectName", next); } catch { /* local storage unavailable */ }
            }}/>
        </label>}
      </fieldset>
    </aside>;

  const reviseBlocked = mode === "revise" && (!revisable
    ? t("当前可修订前景清单和建模成果。", "Choose a foreground inventory or model to revise.")
    : !listedProjects.length
      ? t("没有可选的已有项目。", "No existing projects to revise.")
      : !base
        ? t("该项目在此节点下没有可用的正式版本。请另选项目或父版，或改用新建。", "This project has no saved version for the selected node. Choose another project or version, or create a new task.")
        : "");

  return <div className="plan-layout">
    <PlanEditor key={id} storageId={id} project={{ ...project, sources: files }} catalog={catalog} workflow={workflow}
      pendingPanel={pendingPanel} adopt={adopt} projectName={projectName} blocked={reviseBlocked || ""}
      onNamed={(pid, name) => {
        setListedProjects(old => old.includes(pid) ? old : [...old, pid].sort());
        setProjectNames(old => {
          const next = { ...old };
          if (name) next[pid] = name; else delete next[pid];
          return next;
        });
      }}
      mode={mode} base={base} setFiles={setFiles} busy={busy} setBusy={setBusy} settings={settings} />
  </div>;
}

type EditorProps = Context & {
  storageId: string; mode: Plan["mode"]; base: string; workflow: Workflow; projectName: string; blocked: string;
  setFiles: (files: Project["sources"]) => void; busy: boolean; setBusy: (busy: boolean) => void; settings: ReactNode;
  pendingPanel: string | null; adopt: View["adopt"]; onNamed: (pid: string, name: string) => void;
};

function PlanEditor({ settings, storageId, mode, base, project, catalog, workflow, setFiles, busy, setBusy, pendingPanel, adopt, projectName, onNamed, blocked }: EditorProps) {
  const t = useText();
  const router = useRouter();
  const nodes = planNodes(catalog, workflow);
  const [plan, setPlan] = useState(() => {
    let raw: string | null = null;
    try { raw = localStorage.getItem(storageId); } catch { /* local storage unavailable */ }
    const draft = restorePlan(workflow, mode, base, raw, nodes);
    const originals = base && project.history[workflow.output]?.find(v => v.version === base)?.metadata?.source_ids;
    if (!raw && Array.isArray(originals)) {
      draft.all_sources = false;
      draft.source_ids = originals;
    }
    draft.source_ids = selectedSourceIds(project.sources, draft);
    return draft;
  });
  const [step, setStep] = useState(0);
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [draftError, setDraftError] = useState("");
  const experts = nodes[0]?.experts ?? {};
  const expert = plan.expert && Object.hasOwn(experts, plan.expert) ? plan.expert : "";
  const path = basePath(project);
  const usesDatabase = workflow.fields.some(field => field.id === "database");
  const buildsModel = nodes.some(node => Object.values(node.agents).some(role => role.controls?.includes("build_model")));
  const connection = useOpenLcaDatabase(usesDatabase);
  const [baselineReady, setBaselineReady] = useState(!base);
  const [parentDoc, setParentDoc] = useState<Record<string, unknown> | null>(null);
  const databaseEdited = useRef(false);
  const latestPlan = useRef(plan);
  latestPlan.current = plan;
  useEffect(() => {
    if (!base) return;
    const controller = new AbortController();
    const { signal } = controller;
    // Only reuse explicit, same-named study fields. A late response must not replace edits.
    request<Record<string, unknown>>(
      path + "/history/" + encodeURIComponent(workflow.output) + "/" + encodeURIComponent(base), { signal }
    ).then(data => {
      if (signal.aborted) return;
      setParentDoc(data);
      const context = data.context && typeof data.context === "object" ? data.context as Record<string, unknown> : null;
      if (!context) return;
      const inherited = Object.fromEntries(workflow.fields.flatMap(({ id }) =>
        typeof context[id] === "string" ? [[id, context[id]]] : []));
      setPlan(prev => ({ ...prev, fields: { ...inherited, ...prev.fields } }));
      setPreview(undefined);
    }).catch(err => { if (!signal.aborted) setError(message(err)); })
      .finally(() => { if (!signal.aborted) setBaselineReady(true); });
    return () => controller.abort();
  }, [base, path, workflow]);
  const items = parentItems(parentDoc);
  const sourceNames = new Map(project.sources.map(file => [file.id, file.name]));
  function setRevision(item_id: string, requestText: string, selected: boolean, evidence_id?: string) {
    const rest = (plan.revisions ?? []).filter(item => item.item_id !== item_id);
    const revisions: ItemRevision[] = selected ? [...rest, { item_id, request: requestText, ...(evidence_id ? { evidence_id } : {}) }] : rest;
    update({ revisions });
  }

  const labels = [t("计划", "Plan"), t("输入资料", "Inputs"), t("智能体设置", "Agents"), t("确认并运行", "Review")];
  const icons = [BookOpen, Database, Users, Eye];
  function update(patch: Partial<PlanDraft>, files = project.sources) {
    const next = { ...plan, ...patch };
    next.source_ids = selectedSourceIds(files, next);
    setPreview(undefined); setError(""); setPlan(next);
    try { localStorage.setItem(storageId, JSON.stringify({ ...next, inputVersion: 3 })); setDraftError(""); }
    catch { setDraftError(t("浏览器未能保存草稿。切换前请复制计划。", "Local save failed. Copy the plan before switching.")); }
  }

  // A reachable IPC endpoint does not establish which copy the user authorized.
  const connectedDatabase = !buildsModel && connection.status === "ok" ? connection.database : "";
  useEffect(() => {
    if (!usesDatabase || !baselineReady || busy || !connectedDatabase || databaseEdited.current) return;
    const current = latestPlan.current;
    if (current.fields.database?.trim()) return;
    const next = { ...current, fields: { ...current.fields, database: connectedDatabase } };
    latestPlan.current = next;
    setPlan(next);
    setPreview(undefined);
    try { localStorage.setItem(storageId, JSON.stringify({ ...next, inputVersion: 3 })); setDraftError(""); }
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
  async function panelTarget(show = true): Promise<Project> {
    const decision = decidePanelTarget({
      current: { project_id: project.project_id, run: project.run },
      pending: created.current ?? pendingPanel,
    });
    if ("reuse" in decision) {
      if (decision.reuse === project.project_id) return rememberName(project);
      const reused = await request<Project>(projectPath(decision.reuse));
      // A pending project that has since run is no longer reusable.
      if (!reused.run) {
        if (show) { adopt(reused, reused.project_id); setFiles(reused.sources); }
        return rememberName(reused);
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
    return rememberName(target);
  }

  async function rememberName(target: Project): Promise<Project> {
    if (mode !== "new") return target;
    const saved = await send<{ project_id: string; name: string }>(projectPath(target.project_id) + "/name", { name: projectName }, "PUT");
    onNamed(saved.project_id, saved.name);
    return { ...target, name: saved.name };
  }

  async function resolve(start = false) {
    if (busy || (start && !preview)) return;
    if (blocked) { setError(blocked); return; }
    setError(""); setBusy(true);
    try {
      // New tasks use a hidden panel project. Revision stays on the chosen study.
      const target = mode === "revise" ? project : await panelTarget();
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
      const body = activePlan(current, workflow, nodes);
      if (REVISION_LOCKED && (body.mode !== "new" || body.base)) {
        throw new Error(revisionLockMessage(t));
      }
      if (!start) setPlan(prev => ({ ...prev, source_ids: sourceIds }));
      if (start) {
        const latest = await request<Run | null>(targetPath + "/run");
        if (latest && canResume(latest.status) && !window.confirm(t(
          "有未交付的任务。新运行会替换续跑入口，同一主文件的未交稿将另存为检查点。确定开始新运行？",
          "A task is paused. Starting replaces its resume action and checkpoints any draft for the same document. Start a new run?"
        ))) return;
        await send(targetPath + "/start", { ...body, token: preview!.token });
        // The next task of the same type reuses this draft key.
        if (plan.contacts) update({ contacts: undefined }, currentProject.sources);
        router.push("/runs?" + new URLSearchParams({ project: target.project_id }));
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
      {step === 0 && blocked && <p role="status">{blocked}</p>}
      {step === 0 &&
        <div className="lca-path plan-details-heading" role="heading" aria-level={3}><ClipboardList size={16} aria-hidden="true"/>{t("计划细节", "Plan details")}</div>}
      {buildsModel && (step === 0 || (step === 3 && preview)) && <div className="status-banner warn">
        <strong>{t("将写入当前 openLCA 数据库", "Writes to the current openLCA database")}</strong>
        <p>{t("请在 openLCA 桌面端核对活动数据库和 IPC 端口。",
          "Verify the active database and IPC port in openLCA Desktop.")}</p>
      </div>}
      {step === 0 && mode === "revise" && !blocked && <section className="lca-stack plan-revision-items">
        <strong>{t("已有成果", "Saved result")}</strong>
        {buildsModel
          ? <small>{t("从归档载入工序、连接和用量。原产品系统无需保留。重新核对供方后新建模型，旧版结果保留。", "Loads archived processes, links and amounts. After checking providers, the run builds a new system and keeps the previous results.")}</small>
          : <small>{t("勾选条目写下要求，或直接指定要采用的来源。", "Select an item to add instructions or choose a reading directly.")}</small>}
        {!items.length && <p>{t("父版没有可点名的条目。可只填写整稿说明。", "The parent version has no named items. A whole-document note is enough.")}</p>}
        {items.map(item => {
          const chosen = (plan.revisions ?? []).find(row => row.item_id === item.item_id);
          const amount = [item.quantity ?? "—", item.unit || ""].filter(Boolean).join(" ");
          return <div className="lca-box lca-stack" key={item.item_id}>
            <label className="lca-actions">
              <input type="checkbox" checked={!!chosen}
                onChange={e => setRevision(item.item_id, chosen?.request ?? "", e.target.checked)}/>
              <strong>{item.item_id}</strong> {item.label}
            </label>
            <small>{t("原值", "Original")} · {amount || "—"} · {t("出处", "Source")} · {item.refs.join("；") || "—"}</small>
            {item.choices.length > 0 && <label className="lca-field">
              <span>{t("父版采用", "Previously used")} · {item.selected || t("待定", "Pending")} · {item.reason}</span>
              {t("本次指定来源", "Use this reading")}
              <select value={chosen?.evidence_id || ""} onChange={e => setRevision(item.item_id,
                chosen?.request ?? "", Boolean(e.target.value || chosen?.request), e.target.value)}>
                <option value="">{t("不另行指定", "No new instruction")}</option>
                {item.choices.map(c => <option value={c.id} key={c.id}>
                  {c.id} · {c.amount} · {sourceNames.get(c.ref.split("#", 1)[0])} · {c.ref}
                </option>)}
              </select>
            </label>}
            {chosen && <textarea rows={3} value={chosen.request} required={!chosen.evidence_id}
              placeholder={t("写下这一条的修改要求", "Describe the change for this item")}
              onChange={e => setRevision(item.item_id, e.target.value, true, chosen.evidence_id)}/>}
          </div>;
        })}
      </section>}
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
        {Object.keys(experts).length > 0 && <label className="lca-field">
          {t("专家提示词", "Expert guidance")}
          <select value={expert} onChange={e => update({ expert: e.target.value })}>
            <option value="">{t("关闭", "Off")}</option>
            {Object.entries(experts).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
          </select>
          <small>{t("应用于本节点所有岗位。可在运行预览中查看全文。", "Applies to every role in this node. Inspect the full text in the run preview.")}</small>
        </label>}
        <label className="lca-field">{mode === "revise" ? t("整稿说明", "Whole-document notes") : t("研究计划与补充要求", "Study plan and instructions")}
          <textarea rows={6} value={plan.notes} onChange={e => update({ notes: e.target.value })}
            placeholder={mode === "revise"
              ? t("可补充整稿要求，例如保留运输数据或改交付基准。", "Add whole-document notes, such as keeping transport data or changing the basis.")
              : t("可粘贴完整研究计划，注明计算口径、边界、不确定性与交付要求。", "Paste study notes, scope, uncertainties or deliverable requirements.")}/>
        </label>
      </>}
      <div className="plan-input-panel" hidden={step !== 1}>
        <div className="lca-actions plan-input-options">
          <small>{t("可混合上传表格、文献、文本或已有成果 JSON。所选文件均按原件读取，只校验本次输出。", "Select any combination of spreadsheets, papers, text or exported JSON. Files are sources. Only this task’s output is checked against its schema.")}</small>
        </div>
        <Sources path={path} files={project.sources} onBusy={setBusy}
          preparePath={mode === "revise" ? undefined : async () => basePath(await panelTarget(false))}
          selectedIds={plan.source_ids}
          onSelect={ids => update({ source_ids: ids, all_sources: ids.length === project.sources.length })}
          onUpload={async (added, uploadedTo) => {
            // Show the hidden panel project only after its files are stored, so the
            // file list is not reset to the empty project while the upload finishes.
            if (uploadedTo !== path) {
              const stored = await request<Project>(uploadedTo).catch(() => null);
              if (stored) adopt(await rememberName(stored), stored.project_id);
            } else {
              await rememberName(project);
            }
            // Files uploaded into a fresh panel project start a new selection there.
            const before = uploadedTo === path ? project.sources : [];
            const kept = uploadedTo === path ? plan.source_ids : [];
            const all = [...new Map([...before, ...added].map(file => [file.id, file])).values()];
            setFiles(all);
            update({
              source_ids: [...kept, ...added.map(file => file.id)],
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
          <dt>{t("本次资料", "Selected files")}</dt>
          <dd>{plan.source_ids.length ? plan.source_ids.map(id => {
            const file = project.sources.find(source => source.id === id);
            return <div key={id}>{file?.name} <small>{id}</small>{file?.note && <p>{file.note}</p>}</div>;
          }) : "—"}</dd>
          {workflow.fields.map(({ id, label, options, placeholder }) => <div className="lca-pair" key={id}>
            <dt>{label}</dt><dd>{options ? options[plan.fields[id]] || placeholder || "—" : plan.fields[id] || "—"}</dd>
          </div>)}
          {Object.keys(experts).length > 0 && <><dt>{t("专家提示词", "Expert guidance")}</dt><dd>{experts[expert] || t("关闭", "Off")}</dd></>}
          {plan.notes && <><dt>{t("要求", "Instructions")}</dt><dd>{plan.notes}</dd></>}
          {mode === "revise" && preview.revision_notes && <>
            <dt>{t("条目-用户意见", "Item notes")}</dt>
            <dd><pre className="plan-revision-notes">{preview.revision_notes.content}</pre></dd>
          </>}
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
            update({ ...current, fields, contacts: undefined, ...(imported.notes !== undefined ? { notes: imported.notes } : {}) });
          }}/>
      </>}
    </fieldset>
  </div>;
}

export default function PlanPage() {
  const t = useText();
  return <Workspace title={t("LCA 计划", "LCA plan")} titleIcon={<ClipboardList className="plan-title-icon" size={20} strokeWidth={1.75} aria-hidden="true"/>} fixedHeight>{view => <Setup {...view}/>}</Workspace>;
}
