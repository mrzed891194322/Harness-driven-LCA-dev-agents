"use client";

import { useEffect, useState } from "react";
import { Bot, Boxes, ChevronRight, Cpu, FileText, MessagesSquare, Save, SlidersHorizontal, Wrench, X } from "lucide-react";
import "./agent-options.css";
import { AgentTopology } from "./agent-topology";
import { apiFetch } from "../../lib/api";
import { modelChoices, type ModelRow } from "../../lib/model-options";
import { agentOperations, contactDefault, contactNames, type NodeSpec, type Plan, type Role } from "../../lib/workspace";
import { useSettings } from "../settings/settings-context";
import { message, Notice, ReadHint, request, send, useText } from "../workspace";

type Props = { nodes: NodeSpec[]; plan: Plan; update: (values: Partial<Plan>) => void };
type Models = { default_ref?: string; models?: ModelRow[] };
type Prompts = { prompts: Record<string, string> };

function ContactNotes({ name, role, plan, update }: Pick<Props, "plan" | "update"> & { name: string; role: Role }) {
  const t = useText();
  const contacts = contactNames(role);
  if (!contacts.length) return null;
  const notes = plan.contacts?.[name] ?? {};
  function change(to: string, text: string) {
    const next = { ...notes };
    if (text) next[to] = text;
    else delete next[to];
    const overrides = { ...plan.contacts };
    if (Object.keys(next).length) overrides[name] = next;
    else delete overrides[name];
    update({ contacts: Object.keys(overrides).length ? overrides : undefined });
  }
  return <details className="flow-block">
    <summary><MessagesSquare className="flow-block-icon" size={15} aria-hidden="true"/>
      <h4>{t("联系人与协作约定", "Contact instructions")}</h4><ChevronRight className="flow-block-chevron" size={14} aria-hidden="true"/></summary>
    <div className="flow-block-body flow-prompt">
      <small>{t("本次填写的说明会替换默认约定。留空沿用默认，联系权限不变。",
        "Replace the default instructions for this run. Leave blank to keep the default. Permissions stay the same.")}</small>
      {contacts.map(to => <div key={to} className="flow-contact">
        <div className="lca-bar">
          <code>{name} → {to}</code>
          <button type="button" disabled={!notes[to]} onClick={() => change(to, "")}
            aria-label={t("恢复默认", "Restore default") + " · " + to}>{t("恢复默认", "Restore default")}</button>
        </div>
        <small>{contactDefault(role, to) || t("默认无说明", "No default instructions")}</small>
        <textarea rows={4} aria-label={t("本次协作约定", "Instructions for this run") + " · " + name + " → " + to}
          placeholder={t("本次说明（可选）", "Instructions for this run (optional)")}
          value={notes[to] ?? ""} onChange={e => change(to, e.target.value)}/>
      </div>)}
    </div>
  </details>;
}

export function AgentOptions({ nodes, plan, update }: Props) {
  const t = useText();
  const { revision } = useSettings();
  const [models, setModels] = useState<Models>({});
  const [prompts, setPrompts] = useState<Prompts["prompts"]>({});
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [modelsLoading, setModelsLoading] = useState(true);
  const [modelError, setModelError] = useState("");
  const [modelStatus, setModelStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [selection, setSelection] = useState<{ node: string; agent?: string } | null>(null);
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const selectedNode = selection ? nodes.find(node => node.id === selection.node) : undefined;
  const selectedAgent = selectedNode && selection?.agent ? selectedNode.agents[selection.agent] : undefined;
  const operations = selectedAgent ? agentOperations(selectedAgent) : [];
  const roleId = selectedNode && selection?.agent ? selectedNode.id + "." + selection.agent : "";
  const extra = plan.prompts[roleId] || "";
  const setPrompt = (text: string) => update({ prompts: { ...plan.prompts, [roleId]: text } });
  function choose(next: { node: string; agent?: string } | null) {
    setSelection(next);
    setInspectorOpen(true);
  }
  useEffect(() => {
    let cancelled = false;
    setModelsLoading(true);
    setModelError("");
    apiFetch("/api/workflow/models", { cache: "no-store" })
      .then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || response.statusText);
        if (!cancelled) setModels(data);
      }).catch(err => { if (!cancelled) setModelError(message(err)); })
      .finally(() => { if (!cancelled) setModelsLoading(false); });
    request<Prompts>("prompts").then(data => { if (!cancelled) setPrompts(data.prompts); })
      .catch(err => { if (!cancelled) setError(message(err)); });
    return () => { cancelled = true; };
  }, [revision]);

  async function savePrompt(text: string) {
    const name = window.prompt(t("常用提示名称", "Name this prompt"))?.trim();
    if (!name || (Object.hasOwn(prompts, name) && !window.confirm(t("此名称已存在，覆盖现有提示？", "Replace the saved prompt?")))) return;
    setBusy(true); setStatus(""); setError("");
    try {
      const result = await send<Prompts>("prompts", { name, text });
      setPrompts(result.prompts); setStatus(t("已保存常用提示", "Prompt saved") + " · " + name);
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  async function saveModel(profile_id: string) {
    setBusy(true); setModelError(""); setModelStatus("");
    try {
      const response = await apiFetch("/api/models/selection", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ profile_id }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || response.statusText);
      setModels(prev => ({ ...prev, default_ref: profile_id }));
      setModelStatus(t("已更新默认模型", "Default model updated"));
      update({});
    } catch (err) { setModelError(message(err)); }
    finally { setBusy(false); }
  }

  return <div className="plan-roles-board" data-inspector={inspectorOpen ? "true" : "false"}>
    <div className="flow-toolbar">
      <button type="button" className="flow-config" onClick={() => choose(null)}>
        <SlidersHorizontal size={16} strokeWidth={1.75} aria-hidden="true"/>{t("配置面板", "Configuration")}
      </button>
    </div>

    <AgentTopology nodes={nodes} plan={plan} defaultModel={models.default_ref}
      selection={inspectorOpen ? selection : null} onSelect={choose}/>

    {inspectorOpen && <aside className="flow-inspector" aria-label={t("角色配置", "Role configuration")}>
      <nav className="flow-crumb" aria-label={t("配置位置", "Configuration location")}>
        {selectedNode ? <>
          <button type="button" className="flow-crumb-link" onClick={() => choose(null)}>{t("配置面板", "Configuration")}</button>
          <ChevronRight className="flow-crumb-sep" size={14} aria-hidden="true"/>
          {selectedAgent ? <>
            <button type="button" className="flow-crumb-link" onClick={() => choose({ node: selectedNode.id })}>{selectedNode.title || selectedNode.id}</button>
            <ChevronRight className="flow-crumb-sep" size={14} aria-hidden="true"/>
            <span className="flow-crumb-current">{selection?.agent}</span>
          </> : <span className="flow-crumb-current">{selectedNode.title || selectedNode.id}</span>}
        </> : <span className="flow-crumb-current">{t("配置面板", "Configuration")}</span>}
      </nav>
      <button type="button" className="flow-close" aria-label={t("关闭", "Close")} onClick={() => setInspectorOpen(false)}>
        <X size={16} aria-hidden="true"/>
      </button>
      <Notice error={error}/>
      {selectedNode && <Notice error={modelError}/>}
      {status && <div className="flow-status" role="status">{status}</div>}
      {selectedNode && selectedAgent && selection?.agent ? <section className="flow-detail" key={roleId}>
        <h3>{selectedNode.title || selectedNode.id} · {selection.agent}</h3>
        <div className="flow-role-meta">
          {selectedNode.entry === selection.agent && <span className="badge badge-off">{t("入口", "Entry")}</span>}
          {selectedNode.delivery.by === selection.agent && <span className="badge badge-ok">{t("交卷人", "Submitter")}</span>}
          <small>{plan.models[roleId] || selectedAgent.model || models.default_ref || t("采用默认配置", "Inherit")}</small>
        </div>
        {selectedAgent.task && <p className="flow-task">{selectedAgent.task}</p>}
        <details className="flow-block" open>
          <summary><Cpu className="flow-block-icon" size={15} aria-hidden="true"/><h4>{t("模型", "Model")}</h4><ChevronRight className="flow-block-chevron" size={14} aria-hidden="true"/></summary>
          <div className="flow-block-body">
            <label className="lca-field">{t("本次使用模型", "Model for this run")}
              <input type="text" list="lca-models" placeholder={selectedAgent.model || models.default_ref || t("采用默认配置", "Inherit")}
                value={plan.models[roleId] || ""} onChange={e => update({ models: { ...plan.models, [roleId]: e.target.value } })}/>
            </label>
          </div>
        </details>
        <details className="flow-block" open>
          <summary><FileText className="flow-block-icon" size={15} aria-hidden="true"/><h4>{t("补充提示", "Additional prompt")}</h4><ChevronRight className="flow-block-chevron" size={14} aria-hidden="true"/></summary>
          <div className="flow-block-body flow-prompt">
            <label className="lca-field">{t("本角色的补充提示", "Additional prompt for this role")}
              <textarea rows={3} value={extra} onChange={e => setPrompt(e.target.value)}/>
            </label>
            <div className="lca-actions">
              <select aria-label={t("插入提示", "Insert prompt")} value="" onChange={e => setPrompt([extra, prompts[e.target.value]].filter(Boolean).join("\n"))}>
                <option value="" disabled>{t("插入常用提示", "Insert a saved prompt")}</option>
                {Object.keys(prompts).map(id => <option key={id}>{id}</option>)}
              </select>
              <button type="button" disabled={!extra.trim() || busy} onClick={() => void savePrompt(extra)}><Save size={15}/>{t("保存为常用", "Save prompt")}</button>
            </div>
          </div>
        </details>
        <ContactNotes name={selection.agent} role={selectedAgent} plan={plan} update={update}/>
        <details className="flow-block">
          <summary><Wrench className="flow-block-icon" size={15} aria-hidden="true"/><h4>{t("可用工具", "Available tools")}</h4><ChevronRight className="flow-block-chevron" size={14} aria-hidden="true"/></summary>
          <div className="flow-block-body">
            <ReadHint/>
            <ul className="flow-path-list">{operations.length ?
              operations.map(tool => <li key={tool}><code className="flow-path-chip">{tool}</code></li>) :
              <li className="flow-empty">{t("无", "None")}</li>}</ul>
          </div>
        </details>
      </section> : <section className="flow-detail">
        <h3>{selectedNode ? selectedNode.title || selectedNode.id : t("角色配置", "Role configuration")}</h3>
        {!selectedNode && <div className="flow-block flow-default-model">
          <div className="flow-block-body">
            <label className="lca-field">
              <span className="flow-default-model-label"><Cpu size={16} aria-hidden="true"/>{t("全局默认模型", "Default model")}</span>
              <select aria-label={t("全局默认模型", "Default model")} value={models.default_ref ?? ""}
                onChange={e => void saveModel(e.target.value)} disabled={busy || modelsLoading}>
                {modelChoices(models.models ?? [], models.default_ref ?? "").choices.map(opt =>
                  <option key={opt.value} value={opt.value} disabled={!opt.value}>{opt.label}</option>)}
              </select>
            </label>
            {modelsLoading && <small role="status">{t("正在载入模型…", "Loading models…")}</small>}
            <Notice error={modelError}/>
            {modelStatus && <div className="flow-status" role="status">{modelStatus}</div>}
          </div>
        </div>}
        {(selectedNode ? [selectedNode] : nodes).map(node => <div className="flow-block" key={node.id}>
          <div className="flow-block-head">
            {selectedNode ? <Bot className="flow-block-icon" size={15} aria-hidden="true"/> : <Boxes className="flow-block-icon" size={15} aria-hidden="true"/>}
            <h4>{selectedNode ? t("角色", "Roles") : node.title || node.id}</h4>
          </div>
          <div className="flow-block-body">
            <ul className="flow-plain-list">
              {Object.entries(node.agents).map(([name, role]) => <li key={name}>
                <button type="button" className="flow-node-pick" onClick={() => choose({ node: node.id, agent: name })}>
                  <span className="flow-option-title"><Bot className="flow-option-icon" size={14} aria-hidden="true"/>
                    <strong>{name}</strong>
                    {node.delivery.by === name && <span className="badge badge-ok">{t("交卷人", "Submitter")}</span>}
                  </span>
                  <small>{plan.models[node.id + "." + name] || role.model || models.default_ref || t("采用默认配置", "Inherit")}</small>
                </button>
              </li>)}
            </ul>
          </div>
        </div>)}
      </section>}
    </aside>}
    <datalist id="lca-models">{models.models?.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</datalist>
  </div>;
}
