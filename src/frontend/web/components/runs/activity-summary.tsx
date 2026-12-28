"use client";

import { History, Pause, Play } from "lucide-react";
import { canResume, type Run } from "../../lib/workspace";
import { toolName, type ActivitySummaryItem } from "../../lib/run-activity";
import { useText } from "../workspace";
import "./activity-summary.css";

export function ActivitySummary({ run, items, nodeTitle, busy, onPause }: {
  run: Run;
  items: ActivitySummaryItem[];
  nodeTitle: (id: string) => string;
  busy: boolean;
  onPause: () => void;
}) {
  const t = useText();
  const running = run.status === "running";
  const statuses: Record<string, string> = {
    running: t("运行中", "Running"), committed: t("已正式交付", "Committed"), paused: t("已暂停", "Paused"),
    waiting_input: t("等待资料", "Awaiting input"), needs_attention: t("需要处理", "Needs attention"),
    failed: t("运行失败", "Failed"), cancelled: t("用户终止", "Cancelled"),
  };
  const tone = canResume(run.status) ? "warn" : run.status === "failed" ? "fail" : "ok";
  const node = run.nodes[run.index];
  const latest = items[items.length - 1];

  return <aside className="run-side" data-testid="run-side" aria-label={t("各分工活动概览", "Agent activity overview")}>
    <div className={`run-node is-${tone}`}>
      <div className="run-node-head">
        <span>{t("当前阶段", "Current stage")}</span>
        <span role="status" className={`badge badge-${tone}${running ? " is-live" : ""}`}>
          {running && <span className="run-live-dot" aria-hidden="true"/>}
          {statuses[run.status] || run.status}
        </span>
      </div>
      <strong title={node ? nodeTitle(node) : undefined}>
        {node ? nodeTitle(node) : run.status === "committed" ? t("全部完成", "All done") : statuses[run.status] || run.status}
      </strong>
      {(latest || running) && <div className="run-node-foot">
        {latest?.sequence != null && <span className="run-node-attempt">{t(`第 ${latest.sequence} 轮`, `Turn ${latest.sequence}`)}</span>}
        {running && <button type="button" className="run-node-action" disabled={busy} onClick={onPause}>
          <Pause size={12} strokeWidth={1.75} aria-hidden="true"/>{t("暂停", "Pause")}
        </button>}
      </div>}
    </div>
    {items.length > 0 && <ul className="activity-summary" data-testid="activity-summary">
      {items.map((item, index) => {
        const active = running && index === items.length - 1;
        const pending = active ? item.pending : [];
        const label = item.status === "delivery" ? t("已交卷", "Submitted")
          : item.status === "checkpoint" ? t("转换完成", "Prepared")
          : item.status === "sent" ? t(`已发送给 ${item.to}`, `Sent to ${item.to}`)
          : item.status === "rejected" ? t("拒收", "Rejected")
          : t("未交卷", "Not submitted");
        const badge = item.status === "delivery" || item.status === "checkpoint" ? "ok"
          : item.status === "rejected" ? "fail" : "off";
        return <li key={item.key} className={`activity-chip${active ? " is-live" : ""}`}>
          <span className="activity-chip-head">
            <span className="activity-chip-mark" role="img" aria-label={active ? t("正在执行", "Running") : t("历史记录", "History")}>
              {active ? <Play size={13} strokeWidth={1.75}/> : <History size={13} strokeWidth={1.75}/>}
            </span>
            <strong>{nodeTitle(item.node)}</strong>
            <small>{item.agent}{item.sequence != null ? t(` · 第 ${item.sequence} 轮`, ` · Turn ${item.sequence}`) : ""}</small>
          </span>
          <span className="activity-chip-body">
            <span>
              {t(`${item.tools} 次工具调用`, `${item.tools} tool calls`)}
              {item.errors > 0 && <em className="activity-chip-err">{t(` · ${item.errors} 个错误`, ` · ${item.errors} errors`)}</em>}
            </span>
            {pending.length > 0 && <span className="activity-chip-running">
              <span className="agent-spinner" aria-hidden="true"/>
              {toolName(pending[pending.length - 1]) || t("工具", "Tool")}
            </span>}
            <span className={`badge badge-${badge}`}>{label}</span>
          </span>
        </li>;
      })}
    </ul>}
  </aside>;
}
