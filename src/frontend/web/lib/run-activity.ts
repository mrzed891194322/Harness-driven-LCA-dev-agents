import type { Run } from "./workspace.ts";

export type Activity = {
  seq?: number;
  time: string;
  type: string;
  node?: string;
  agent?: string;
  turn_id?: string;
  sequence?: number;
  model?: string;
  tool?: string;
  state?: "pending" | "ok" | "err" | "unknown";
  ended?: boolean;
  args?: string;
  result?: string;
  error?: string;
  duration_ms?: number;
  truncated?: string[];
  [key: string]: unknown;
};

export type ActivityResponse = {
  run_id: string;
  available: boolean;
  items: Activity[];
  context: Activity | null;
  total: number;
  summary?: ActivitySummaryItem[];
};

export type ActivityRow =
  | { kind: "turn"; key: string; item: Activity }
  | { kind: "event"; key: string; item: Activity };

export function previewActivity(run: Run): Activity[] {
  return (run.events ?? []).map((event, i) => ({
    ...event,
    seq: i + 1,
    ...(event.type === "tool" ? { state: "unknown" as const } : {}),
  })) as Activity[];
}

/** Group consecutive activity into chronological agent turns. */
export function activityRows(items: Activity[], context: Activity | null = null): ActivityRow[] {
  const rows: ActivityRow[] = [];
  let current: Activity | null = null;

  function header(item: Activity, key: string) {
    rows.push({ kind: "turn", key, item });
    current = item;
  }

  if (context && items.length) header(context, `context-${context.seq ?? 0}`);

  items.forEach((item, i) => {
    const key = `${item.seq ?? i + 1}`;
    if (item.type === "turn") {
      header(item, key);
      return;
    }
    if (item.type === "node" || item.type === "run_end") {
      current = null;
      rows.push({ kind: "event", key, item });
      return;
    }
    if (item.agent) {
      const previous = current as Activity | null;
      const changed = !previous
        || previous.node !== item.node
        || previous.agent !== item.agent
        || Boolean(item.turn_id && previous.turn_id && item.turn_id !== previous.turn_id);
      if (changed) {
        header({ time: item.time, type: "turn", node: item.node, agent: item.agent, turn_id: item.turn_id }, `group-${key}`);
      }
    }
    rows.push({ kind: "event", key, item });
  });
  return rows;
}

export function toolName(tool?: string): string {
  if (!tool) return "";
  const match = /^mcp__(.+?)__(.+)$/.exec(tool);
  return match ? `${match[1]}.${match[2]}` : tool;
}

export type ActivitySummaryItem = {
  key: string;
  node: string;
  agent: string;
  turn_id: string;
  sequence?: number | null;
  tools: number;
  errors: number;
  pending: string[];
  status: "none" | "rejected" | "sent" | "delivery" | "checkpoint";
  to: string;
};

/** Fallback summary for runs that only have preview events. */
export function summarizeActivity(items: Activity[]): ActivitySummaryItem[] {
  const groups: ActivitySummaryItem[] = [];
  let current: ActivitySummaryItem | null = null;
  items.forEach((item, index) => {
    if (item.type === "node" || item.type === "run_end") {
      current = null;
      return;
    }
    if (!item.agent) return;
    const node = String(item.node || "");
    const agent = String(item.agent);
    if (!current || item.type === "turn" || current.node !== node || current.agent !== agent
      || (item.turn_id && current.turn_id && item.turn_id !== current.turn_id)) {
      current = {
        key: String(item.seq ?? index + 1), node, agent, turn_id: item.turn_id || "",
        sequence: item.sequence, tools: 0, errors: 0, pending: [], status: "none", to: "",
      };
      groups.push(current);
    }
    if (item.type === "tool") {
      current.tools += 1;
      if (item.state === "err") current.errors += 1;
      if (item.state === "pending" && !item.ended) current.pending.push(item.tool || "");
    } else if (item.type === "error") current.errors += 1;
    else if (item.type === "rejected") current.status = "rejected";
    else if (item.type === "send") {
      current.status = "sent";
      current.to = String(item.to || "");
    } else if (item.type === "delivery" || item.type === "checkpoint") current.status = item.type;
  });
  return groups;
}
