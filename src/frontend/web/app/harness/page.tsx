"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { message, NodePath, Notice, request, Roles, useText } from "../../components/workspace";
import type { Catalog } from "../../lib/workspace";

export default function HarnessPage() {
  const t = useText();
  const [catalog, setCatalog] = useState<Catalog>();
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const sections = {
    workflows: t("工作流", "Workflows"), nodes: t("节点与角色", "Nodes and agents"),
    schemas: t("数据结构", "Schemas"), tools: t("MCP 工具", "MCP tools"),
  };
  const [section, setSection] = useState<keyof typeof sections>("workflows");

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
        {section === "workflows" && catalog.workflows.map(flow => <article className="lca-box lca-stack" key={flow.id}>
          <header className="lca-bar"><h3>{flow.title}</h3>{origin(flow.id)}</header>
          <p>{flow.description}</p>
          {flow.prepare && <small>{t("仅在选择外部数据时增加前置转换。", "Preparation runs only for external data.")}</small>}
          <NodePath nodes={flow.nodes}/>
          <small>{t("交付目标", "Output")} · current/{flow.output}.json</small>
          <Link href={"/plan?workflow=" + encodeURIComponent(flow.id)}>{t("使用此工作流", "Plan this workflow")} →</Link>
        </article>)}
        {section === "nodes" && catalog.nodes.map(node =>
          <article className="lca-box lca-stack" key={node.id}>
            <div className="lca-bar"><code>{node.id}</code>{origin(node.id)}</div>
            <Roles node={node}/>
          </article>)}
        {(section === "tools" || section === "schemas") && <>
          <p>{section === "tools"
            ? t("角色能使用的具体操作及控制工具将在启动前显示。", "Review each role’s tool permissions before starting.")
            : t("格式检查与研究判断分开进行。校验通过只表示符合结构要求。", "Schema validation does not verify scientific accuracy.")}</p>
          {catalog[section].map(id => <div className="lca-box lca-bar" key={id}>
            <code>{id}</code>{origin(id)}
          </div>)}
        </>}
      </div>
    </div>}
  </main>;
}
