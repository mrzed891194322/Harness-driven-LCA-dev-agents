"use client";

import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AlertCircle, Bot, Check, CheckCircle2, ChevronRight,
  Send, Terminal, Wrench,
} from "lucide-react";
import { activityRows, previewActivity, summarizeActivity, toolName, type ActivitySummaryItem, type Activity, type ActivityResponse } from "../../lib/run-activity";
import { localTime, type Run } from "../../lib/workspace";
import { message, request, useText } from "../workspace";
import "./agent-stream.css";

function text(value: unknown): string {
  if (value == null) return "";
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function oneLine(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function Time({ value }: { value?: string }) {
  if (!value) return null;
  const parsed = new Date(value);
  const clock = Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleTimeString(undefined, { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return <time dateTime={value} title={localTime(value)}>{clock}</time>;
}

export function AgentStream({ run, path, nodeTitle, sidebar }: {
  run: Run;
  path: string;
  nodeTitle: (id: string) => string;
  sidebar: (items: ActivitySummaryItem[]) => ReactNode;
}) {
  const t = useText();
  const [data, setData] = useState<ActivityResponse>();
  const [error, setError] = useState("");
  const running = run.status === "running";
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  const refresh = useRef<(() => void) | null>(null);
  const initial = useRef(true);

  useEffect(() => {
    const controller = new AbortController();
    let pending = false;
    let queued = false;
    async function load() {
      if (pending) { queued = true; return; }
      pending = true;
      try {
        const result = await request<ActivityResponse>(
          `${path}/runs/${encodeURIComponent(run.id)}/activity`, { signal: controller.signal });
        if (!controller.signal.aborted && result.run_id === run.id) {
          setData(result);
          setError("");
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(message(err));
      } finally {
        pending = false;
        if (queued && !controller.signal.aborted) {
          queued = false;
          void load();
        }
      }
    }
    refresh.current = () => void load();
    initial.current = true;
    void load();
    return () => {
      controller.abort();
      refresh.current = null;
    };
  }, [path, run.id]);

  useEffect(() => {
    if (initial.current) { initial.current = false; return; }
    refresh.current?.();
  }, [run]);

  const detailed = data?.run_id === run.id && data.available;
  const loading = !data && !error;
  const items = useMemo(
    () => detailed && data ? data.items : loading ? [] : previewActivity(run),
    [detailed, data, run, loading],
  );
  const rows = useMemo(() => activityRows(items, detailed ? data?.context ?? null : null), [items, detailed, data]);

  useEffect(() => {
    const node = scroller.current;
    if (node && stick.current) node.scrollTop = node.scrollHeight;
  }, [rows, running]);

  const total = detailed && data ? data.total : items.length;

  const summary = useMemo(
    () => detailed && data?.summary ? data.summary : summarizeActivity(items),
    [detailed, data, items],
  );

  return <div className="run-body">
    <div className="lca-stack run-main">
    {error && <p className="status-banner warn" role="status">
      {t("详细执行记录读取失败：", "Could not load detailed activity: ")}{error}
    </p>}
    {total > items.length && <small>
      {t(`显示最近 ${items.length} 条，共 ${total} 条。完整记录保存在本次运行日志中。`,
        `Showing the latest ${items.length} of ${total} events. The full record is saved in this run's log.`)}
    </small>}
    <div
      ref={scroller}
      className="agent-stream"
      data-testid="agent-stream"
      role="log"
      aria-label={t("执行记录", "Run events")}
      aria-live="polite"
      aria-relevant="additions"
      onScroll={() => {
        const node = scroller.current;
        if (node) stick.current = node.scrollHeight - node.scrollTop - node.clientHeight < 64;
      }}
    >
      {items.length === 0 ? <p className="settings-help">
        {loading ? t("正在载入执行记录…", "Loading run activity…")
          : running ? t("正在等待 agent 输出…", "Waiting for agent activity…") : t("还没有运行记录。", "No run activity yet.")}
      </p> : rows.map(row => {
        const item = row.item;
        if (row.kind === "turn") {
          return <h3 className="agent-turn" data-agent={item.agent} key={row.key}>
            <span className="agent-turn-mark" aria-hidden="true"><Bot size={16} strokeWidth={1.75}/></span>
            <span className="agent-turn-node">{item.node != null ? nodeTitle(String(item.node)) : ""}</span>
            {item.agent && <span className="agent-turn-agent">{String(item.agent)}</span>}
            {item.sequence != null && <span className="agent-turn-attempt">{t(`第 ${item.sequence} 轮`, `Turn ${item.sequence}`)}</span>}
            <span className="agent-turn-side">
              {item.model && <span className="agent-turn-model" title={item.model}>{item.model}</span>}
              <Time value={item.time}/>
            </span>
          </h3>;
        }
        if (item.type === "tool") return <ToolRow key={row.key} item={item} running={running}/>;
        if (item.type === "send") return <div className="agent-prose agent-message" key={row.key}>
          <div className="agent-message-head">
            <Send size={14} aria-hidden="true"/>
            <strong>{String(item.agent ?? "")} → {text(item.to)}</strong>
            <Time value={item.time}/>
          </div>
          <AgentProse text={text(item.message)}/>
        </div>;
        if (item.type === "rejected" || item.type === "error") {
          const detail = text(item.error ?? item.errors ?? item.reason ?? item.message ?? item.error_kind);
          const label = item.type === "rejected" ? t("拒收", "Rejected") : t("模型运行出错", "Model error");
          return <div className="agent-error" key={row.key}>
            <AlertCircle size={15} strokeWidth={1.75} aria-hidden="true"/>
            <div className="agent-error-body">
              <strong>{label}{item.tool ? ` · ${toolName(item.tool)}` : ""}</strong>
              {detail && <div className="agent-error-detail">{detail}</div>}
              {item.error && item.errors ? <div className="agent-error-detail">{text(item.errors)}</div> : null}
            </div>
            <Time value={item.time}/>
          </div>;
        }
        return <SystemRow key={row.key} item={item} nodeTitle={nodeTitle}/>;
      })}
      {running && <p className="agent-live">
        <span className="agent-caret" aria-hidden="true"/>
        {t("正在输出", "Working")}
      </p>}
    </div>
    </div>
    {sidebar(summary)}
  </div>;

}

function ToolRow({ item, running }: { item: Activity; running: boolean }) {
  const t = useText();
  const [open, setOpen] = useState(false);
  const name = toolName(item.tool);
  const state = item.state === "pending" && (!running || item.ended) ? "unknown" : item.state ?? "unknown";
  const stateLabel = state === "ok" ? t("完成", "Done")
    : state === "err" ? t("失败", "Failed")
    : state === "pending" ? t("进行中", "In progress")
    : t("未记录返回", "No result recorded");
  const preview = oneLine(item.args || "");
  const hasDetails = Boolean(item.args || item.result || item.error);

  const content = <>
    <ChevronRight className={"agent-tool-chevron" + (hasDetails ? "" : " is-empty")} size={14} strokeWidth={1.75} aria-hidden="true"/>
    <span className="agent-tool-kind" role="img" aria-label={t("工具", "Tool")}><Wrench size={15} strokeWidth={1.75} aria-hidden="true"/></span>
    <span className="agent-tool-name" title={item.tool}>{name || t("工具调用", "Tool call")}</span>
    {preview && <span className="agent-tool-preview">{preview}</span>}
    <span className="agent-tool-state">
      {state === "ok" && <Check size={13} strokeWidth={2} aria-hidden="true"/>}
      {state === "err" && <AlertCircle size={13} strokeWidth={1.75} aria-hidden="true"/>}
      {state === "pending" && <span className="agent-spinner" aria-hidden="true"/>}
      {stateLabel}
      {item.duration_ms != null && <span className="agent-tool-duration">· {item.duration_ms < 1000 ? `${item.duration_ms} ms` : `${(item.duration_ms / 1000).toFixed(1)} s`}</span>}
    </span>
    <Time value={item.time}/>
  </>;

  if (!hasDetails) return <div className="agent-tool" data-state={state}>
    <div className="agent-tool-line">{content}</div>
  </div>;

  return <details className="agent-tool" data-state={state}
    open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="agent-tool-line">{content}</summary>
    {open && <div className="agent-tool-content">
      {item.args && <>
        <small>{t("参数", "Arguments")}</small>
        <pre>{item.args}</pre>
      </>}
      {(item.result || item.error) && <>
        <small>{t("返回结果", "Result")}</small>
        <pre className={state === "err" ? "agent-tool-message" : undefined}>{item.result || item.error}</pre>
      </>}
      {!!item.truncated?.length && <small>
        {t("内容较长，此处仅显示开头部分。完整内容保存在本次运行日志中。", "Long content is shortened here. The full content is saved in this run's log.")}
      </small>}
    </div>}
  </details>;
}

function SystemRow({ item, nodeTitle }: { item: Activity; nodeTitle: (id: string) => string }) {
  const t = useText();
  const [open, setOpen] = useState(false);
  const node = item.node != null ? nodeTitle(String(item.node)) : "";
  let label = item.type;
  let detail = "";
  let extra = "";

  if (item.type === "node") {
    label = t("启动节点", "Node started");
    detail = node || text(item.message);
  } else if (item.type === "delivery" || item.type === "checkpoint") {
    label = item.type === "delivery" ? t("正式交付", "Committed") : t("转换完成", "Prepared");
    detail = [node, text(item.version || item.message)].filter(Boolean).join(" · ");
    const fields: Record<string, unknown> = {};
    for (const key of ["key", "version", "revision", "to", "digest"]) {
      if (item[key] != null) fields[key] = item[key];
    }
    extra = JSON.stringify(fields, null, 2);
  } else if (item.type === "run_end") {
    const statuses: Record<string, string> = {
      paused: t("已暂停", "Paused"), waiting_input: t("等待资料", "Awaiting input"),
      needs_attention: t("需要处理", "Needs attention"), failed: t("运行失败", "Failed"),
      cancelled: t("用户终止", "Cancelled"),
    };
    label = t("运行结束", "Run ended");
    detail = [statuses[text(item.status)] || text(item.status), text(item.reason)].filter(Boolean).join(" · ");
  } else {
    detail = text(item.message);
    extra = JSON.stringify(item, null, 2);
  }

  const long = detail.length > 240 || detail.split("\n").length > 2;
  const expandable = long || Boolean(extra);
  const delivered = item.type === "delivery" || item.type === "checkpoint";

  return <div className={"agent-system" + (open ? " is-open" : "")}>
    <span className="agent-system-mark" aria-hidden="true">
      {delivered ? <CheckCircle2 size={13} strokeWidth={1.75}/> : <Terminal size={13} strokeWidth={1.75}/>}
    </span>
    <Time value={item.time}/>
    <div className="agent-system-text">
      <div>
        <strong>{label}</strong>
        {detail && <> · <span className={long ? (open ? "agent-system-full" : "agent-system-clip") : undefined}>{detail}</span></>}
      </div>
      {open && extra && <pre>{extra}</pre>}
    </div>
    {expandable && <button type="button" className="agent-system-more" aria-expanded={open} onClick={() => setOpen(v => !v)}>
      {open ? t("收起", "Collapse") : extra && !long ? t("详情", "Details") : t("展开", "Expand")}
    </button>}
  </div>;
}

export function AgentProse({ text }: { text: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    if (heading) {
      const Tag = heading[1].length === 1 ? "h4" : "h5";
      blocks.push(<Tag key={blocks.length}>{inline(heading[2])}</Tag>);
      index += 1;
      continue;
    }
    if (isTableRow(line) && isTableSep(line)) {
      blocks.push(<p key={blocks.length}>{inline(line)}</p>);
      index += 1;
      continue;
    }
    if (isTableRow(line)) {
      let header: string[] | null = null;
      if (isTableStart(lines, index)) {
        header = splitCells(lines[index]);
        index += 2;
      }
      const rows: string[][] = [];
      while (index < lines.length && isTableRow(lines[index]) && !isTableSep(lines[index])) {
        rows.push(splitCells(lines[index]));
        index += 1;
      }
      if (index < lines.length && /^\|?\s*…+\s*\|?$/.test(lines[index].trim())) index += 1;
      const width = Math.max(header?.length ?? 0, ...rows.map((row) => row.length), 1);
      blocks.push(
        <div className="agent-table" key={blocks.length}>
          <table>
            {header ? (
              <thead>
                <tr>
                  {padCells(header, width).map((cell, cellIndex) => (
                    <th key={cellIndex}>{inline(cell)}</th>
                  ))}
                </tr>
              </thead>
            ) : null}
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {padCells(row, width).map((cell, cellIndex) => (
                    <td key={cellIndex}>{inline(cell)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (isOrderedItem(line)) {
      const list: string[] = [];
      while (index < lines.length && isOrderedItem(lines[index])) {
        list.push(orderedText(lines[index]));
        index += 1;
      }
      blocks.push(
        <ol key={blocks.length}>
          {list.map((entry, entryIndex) => (
            <li key={entryIndex}>{inline(entry)}</li>
          ))}
        </ol>,
      );
      continue;
    }
    if (/^[-*]\s+/.test(line)) {
      const list: string[] = [];
      while (index < lines.length && /^[-*]\s+/.test(lines[index])) {
        list.push(lines[index].replace(/^[-*]\s+/, ""));
        index += 1;
      }
      blocks.push(
        <ul key={blocks.length}>
          {list.map((entry, entryIndex) => (
            <li key={entryIndex}>{inline(entry)}</li>
          ))}
        </ul>,
      );
      continue;
    }
    const paragraph: string[] = [];
    while (
      index < lines.length &&
      lines[index].trim() &&
      !/^(#{1,3})\s+/.test(lines[index]) &&
      !isOrderedItem(lines[index]) &&
      !/^[-*]\s+/.test(lines[index]) &&
      !isTableRow(lines[index])
    ) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push(<p key={blocks.length}>{inline(paragraph.join(" "))}</p>);
  }
  return <Fragment>{blocks}</Fragment>;
}

function isOrderedItem(line: string): boolean {
  return /^\d+[.)）、]\s+/.test(line);
}

function orderedText(line: string): string {
  return line.replace(/^\d+[.)）、]\s+/, "");
}

function isTableRow(line: string): boolean {
  const trimmed = line.trim();
  return trimmed.startsWith("|") && trimmed.slice(1).includes("|");
}

function isTableSep(line: string): boolean {
  const cells = splitCells(line);
  return cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell));
}

function isTableStart(lines: string[], index: number): boolean {
  return index + 1 < lines.length && isTableRow(lines[index]) && isTableSep(lines[index + 1]);
}

function splitCells(line: string): string[] {
  let raw = line.trim();
  if (raw.startsWith("|")) raw = raw.slice(1);
  if (raw.endsWith("|")) raw = raw.slice(0, -1);
  return raw.split("|").map((cell) => cell.trim());
}

function padCells(cells: string[], width: number): string[] {
  return Array.from({ length: width }, (_, index) => cells[index] ?? "");
}

function inline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**")) {
      parts.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    } else {
      parts.push(<code key={key}>{token.slice(1, -1)}</code>);
    }
    key += 1;
    last = match.index + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

