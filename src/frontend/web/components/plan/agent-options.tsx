"use client";

import { useEffect, useState } from "react";
import { Save } from "lucide-react";
import { apiFetch } from "../../lib/api";
import { modelChoices, type ModelRow } from "../../lib/model-options";
import type { NodeSpec, Plan } from "../../lib/workspace";
import { useSettings } from "../settings/settings-context";
import { message, Notice, request, send, useText } from "../workspace";

type Props = { nodes: NodeSpec[]; plan: Plan; update: (values: Partial<Plan>) => void };
type Models = { default_ref?: string; models?: ModelRow[] };
type Prompts = { prompts: Record<string, string> };

export function AgentOptions({ nodes, plan, update }: Props) {
  const t = useText();
  const { revision } = useSettings();
  const [models, setModels] = useState<Models>({});
  const [prompts, setPrompts] = useState<Prompts["prompts"]>({});
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let cancelled = false;
    apiFetch("/api/workflow/models", { cache: "no-store" })
      .then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || response.statusText);
        if (!cancelled) setModels(data);
      }).catch(err => { if (!cancelled) setError(message(err)); });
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
    setBusy(true); setError(""); setStatus("");
    try {
      const response = await apiFetch("/api/models/selection", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ profile_id }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || response.statusText);
      setModels(prev => ({ ...prev, default_ref: profile_id }));
      setStatus(t("已更新默认模型", "Default model updated"));
      update({});
    } catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  return <div className="lca-stack">
    <label className="lca-field">{t("全局默认模型", "Default model")}
      <select value={models.default_ref ?? ""} onChange={e => void saveModel(e.target.value)} disabled={busy}>
        {modelChoices(models.models ?? [], models.default_ref ?? "").choices.map(opt =>
          <option key={opt.value} value={opt.value} disabled={!opt.value}>{opt.label}</option>)}
      </select>
    </label>
    <Notice error={error}/>
    {status && <div role="status">{status}</div>}
    {nodes.map(node => <section key={node.id} className="lca-stack">
      <h3>{node.title || node.id}</h3>
      {Object.entries(node.agents).map(([name, role]) => {
        const roleId = node.id + "." + name;
        const extra = plan.prompts[roleId] || "";
        const setPrompt = (text: string) => update({ prompts: { ...plan.prompts, [roleId]: text } });
        return <details key={name} className="lca-detail">
          <summary>{name}{node.delivery.by === name && <span className="badge badge-ok">{t("交卷人", "Submitter")}</span>}
            <small>{plan.models[roleId] || role.model || models.default_ref}</small></summary>
          <p>{role.task}</p>
          <label className="lca-field">{t("本次使用模型", "Model for this run")}
            <input type="text" list="lca-models" placeholder={role.model || models.default_ref || t("采用默认配置", "Inherit")}
              value={plan.models[roleId] || ""} onChange={e => update({ models: { ...plan.models, [roleId]: e.target.value } })} />
          </label>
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
        </details>;
      })}
    </section>)}
    <datalist id="lca-models">{models.models?.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}</datalist>
  </div>;
}
