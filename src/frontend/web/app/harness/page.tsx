"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { message, Notice, request, Roles, useText } from "../../components/workspace";
import { plansForNode, planTitle, type Catalog } from "../../lib/workspace";

export default function HarnessPage() {
  const t = useText();
  const [catalog, setCatalog] = useState<Catalog>();
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const sections = {
    nodes: t("节点与 Agent", "Nodes and agents"),
    schemas: t("数据结构", "Schemas"), tools: t("MCP 工具", "MCP tools"),
  };
  const [section, setSection] = useState<keyof typeof sections>("nodes");

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setError(""); setCatalog(undefined);
    request<Catalog>("catalog", { signal })
      .then(result => { if (!signal.aborted) setCatalog(result); })
      .catch(err => { if (!signal.aborted) setError(message(err)); });
    return () => controller.abort();
  }, [reload]);

  function origin(id: string) {
    const personal = catalog?.origins?.[section + "/" + id] === "personal";
    return <span className={"badge " + (personal ? "badge-ok" : "badge-off")}>
      {personal ? t("个人", "Personal") : t("内置", "Built in")}
    </span>;
  }

  return <main className="settings-card lca-app">
    <header className="lca-bar">
      <h2>Harness</h2>
      <button onClick={() => setReload(n => n + 1)}><RefreshCw size={16}/>{t("重新加载", "Refresh")}</button>
    </header>
    <Notice error={error}/>
    {catalog && <div className="lca-split">
      <aside className="lca-stack">
        {(Object.keys(sections) as (keyof typeof sections)[]).map(key =>
          <button aria-pressed={section === key} key={key} onClick={() => setSection(key)}>
            {sections[key]} · {catalog[key].length}
          </button>)}
        <p>{t("个人配置存放在 .local/harness/。运行中的配置保持不变。", "Personal definitions live in .local/harness/. Active runs keep their original settings.")}</p>
      </aside>
      <div className="lca-stack">
        {section === "nodes" && !catalog.nodes.length && <p>{t("当前没有可用的节点。", "No nodes available.")}</p>}
        {section === "nodes" && catalog.nodes.map(node => {
          const plans = plansForNode(catalog, node.id);
          const output = node.output ?? plans[0]?.output;
          return <article className="lca-box lca-stack" key={node.id}>
            <header className="lca-bar"><code>{node.id}</code>{origin(node.id)}</header>
            <Roles node={node}/>
            {output && <small>{t("交付目标", "Output")} · current/{output}.json</small>}
            {plans.map(plan => <div className="lca-stack" key={plan.id}>
              {plan.description && plan.description !== node.description && <p>{plan.description}</p>}
              <Link href={"/plan?workflow=" + encodeURIComponent(plan.id)}>
                {t("新建计划", "Create plan")}{(plans.length > 1 || plan.id !== node.id) && " · " + planTitle(plan)} →
              </Link>
            </div>)}
          </article>;
        })}
        {(section === "tools" || section === "schemas") && <>
          <p>{section === "tools"
            ? t("在「节点与 Agent」中查看每个 Agent 可用的操作。", "See each agent’s available operations under Nodes and agents.")
            : t("格式检查与研究判断分开进行。校验通过只表示符合结构要求。", "Schema validation does not verify scientific accuracy.")}</p>
          {catalog[section].map(id => <div className="lca-box lca-bar" key={id}>
            <code>{id}</code>{origin(id)}
          </div>)}
        </>}
      </div>
    </div>}
  </main>;
}
