/**
 * Maps Pi SDK session events to `turn.event` records for the host.
 *
 * Kinds: tool_call | tool_result | text | turn_end. Text deltas are coalesced
 * into paragraphs so the host does not get one record per token.
 */

export const SUMMARY_LIMIT = 300;
const ARG_VALUE_LIMIT = 200;
const TEXT_FLUSH_CHARS = 1500;
const BULKY_ARG_KEYS = new Set([
  "content",
  "contents",
  "old_string",
  "new_string",
  "old_text",
  "new_text",
  "patch",
  "diff",
]);

export type ActivityKind = "tool_call" | "tool_result" | "text" | "turn_end";

export interface ActivityEvent {
  session_key: string;
  kind: ActivityKind;
  ts: string;
  tool?: string;
  tool_call_id?: string;
  args?: Record<string, unknown>;
  result?: unknown;
  summary: string;
  is_error?: boolean;
  handoff?: boolean;
  duration_ms?: number;
}

export type ActivityEmit = (event: ActivityEvent) => void;

export function clip(text: string, limit = SUMMARY_LIMIT): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= limit ? flat : `${flat.slice(0, limit).trimEnd()}…`;
}

/** System actions that can end an LCA turn. */
export function isHandoffTool(name: string): boolean {
  return /(^|__|\.)(send|deliver|pause)$/.test(name);
}

/** Keep small scalar args; replace bulky text with its length so records stay small. */
export function compactArgs(args: unknown): Record<string, unknown> {
  if (!args || typeof args !== "object" || Array.isArray(args)) {
    return {};
  }
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(args as Record<string, unknown>)) {
    if (value === null || value === undefined) continue;
    if (typeof value === "string") {
      out[key] =
        BULKY_ARG_KEYS.has(key) && value.length > 80
          ? `<${value.length} chars>`
          : clip(value, ARG_VALUE_LIMIT);
    } else if (typeof value === "number" || typeof value === "boolean") {
      out[key] = value;
    } else {
      const json = safeJson(value);
      out[key] = json.length > ARG_VALUE_LIMIT ? `<${json.length} chars json>` : value;
    }
  }
  return out;
}

const PREFERRED_ARG_KEYS = ["command", "cmd", "path", "file_path", "pattern", "query", "url"];

export function argsSummary(args: unknown): string {
  if (!args || typeof args !== "object") {
    return "";
  }
  const record = args as Record<string, unknown>;
  for (const key of PREFERRED_ARG_KEYS) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) {
      return clip(value);
    }
  }
  const compact = compactArgs(args);
  return Object.keys(compact).length ? clip(safeJson(compact)) : "";
}

export function resultSummary(result: unknown): string {
  if (result === null || result === undefined) return "";
  if (typeof result === "string") return clip(result);
  if (typeof result === "object") {
    const content = (result as { content?: unknown }).content;
    if (Array.isArray(content)) {
      const text = content
        .map((part) =>
          part && typeof part === "object" && (part as { type?: string }).type === "text"
            ? String((part as { text?: unknown }).text ?? "")
            : "",
        )
        .filter(Boolean)
        .join(" ");
      if (text) return clip(text);
    }
    const message = (result as { message?: unknown }).message;
    if (typeof message === "string") return clip(message);
  }
  return clip(safeJson(result));
}

function safeJson(value: unknown): string {
  try {
    return JSON.stringify(value) ?? "";
  } catch {
    return String(value);
  }
}

function formatFieldPath(field: string): string {
  return field.replace(/\.(\d+)(?=\.|$)/g, "[$1]");
}

/** Pi's argument validator repeats the entire patch on errors. Keep the diagnostic only. */
function validationDiagnostic(text: string): string {
  if (!text.startsWith("Validation failed for tool ")) return text;
  // Keep one field path only, never echo a submitted value or the argument block.
  const first = text.split("\n\n", 1)[0].split("\n").find(line => /^\s*- /.test(line)) ?? "";
  const rawField = /^\s*- ([a-zA-Z_][\w.\[\]]{0,79}):/.exec(first)?.[1];
  const field = rawField ? formatFieldPath(rawField) : undefined;
  const missingAjv = /required property ['"]([a-zA-Z_]\w{0,60})['"]/.exec(first)?.[1];
  if (missingAjv) {
    return `请补填 ${field ? field + "." : ""}${missingAjv}。`;
  }
  if (field && /: missing\s*$/.test(first)) return `请补填 ${field}。`;
  if (field && /: unknown field\s*$/.test(first)) return `请删去未定义参数 ${field}。`;
  if (field && /: (?:expected at least \d+ characters|expected to match \\S)\s*$/.test(first)) {
    return `${field} 不能为空字符串。`;
  }
  const enumerated = /: expected one of (\[.{1,120}\])\s*$/.exec(first)?.[1];
  if (field && enumerated) return `${field} 请从 ${enumerated} 中选择。`;
  const typed = /: expected ([\w or]+), got (\w+)\s*$/.exec(first);
  if (field && typed) return `${field} 请传 ${typed[1]}。`;
  const pattern = /: expected to match (\S+)\s*$/.exec(first)?.[1];
  if (field && pattern) return `${field} 格式不符（须匹配 ${pattern}）。`;
  const expected = /must be (integer|object|array|boolean|string|number)\b/.exec(first)?.[1];
  if (field && expected) return `${field} 请传 ${expected}。`;
  return field ? `${field} 参数不符合工具定义。` : "参数不符合工具定义。";
}

/** Show the error sentence to the model, keeping the original code in the audit. */
export function modelDiagnostic(text: string, helpFor?: string): string {
  const result = parseAuditText(text);
  if (result && typeof result === "object" && "error" in result && typeof result.error === "string") {
    if ("code" in result && result.code === "permission_denied") return "当前角色无权限。";
    const tip = "tips" in result && typeof result.tips === "string" ? result.tips.slice(0, 160) : "";
    const message = tip && !result.error.includes(tip) ? result.error + " " + tip : result.error;
    const ref = "help" in result && result.help;
    if (helpFor && ref && typeof ref === "object" && "tool" in ref && "topic" in ref) {
      const { tool, topic } = ref;
      if (typeof tool === "string" && typeof topic === "string" &&
          /^[a-z][a-z0-9_]{0,39}$/.test(tool) && /^[a-z][a-z0-9_]{0,39}$/.test(topic) &&
          helpFor.startsWith(`mcp__${tool}__`)) {
        return message + ` 可查 workflow.help(tool="${tool}", topic="${topic}")。`;
      }
    }
    return message;
  }
  return validationDiagnostic(text);
}

// Keep a stable reason in the audit while the model still gets one sentence.
function auditText(text: string, isError: boolean): unknown {
  if (isError && text.startsWith("Validation failed for tool ")) {
    return { ok: false, code: "invalid_arguments", error: validationDiagnostic(text) };
  }
  return parseAuditText(text);
}

/** Omit provider internals and binary attachments from the audit. */
function auditResult(result: any, isError: boolean): unknown {
  if (!Array.isArray(result?.content)) {
    const value = typeof result === "string" ? result : result?.message ?? null;
    return isError && typeof value === "string" ? auditText(value, true) : value;
  }
  const parts = result.content.map((part: any) => {
    if (part?.type !== "text") return { type: part?.type ?? "unknown", omitted: true };
    const text = String(part.text ?? "");
    return auditText(text, isError);
  });
  return parts.length === 1 ? parts[0] : parts;
}

function parseAuditText(text: string): unknown {
  // An MCP response may be a JSON object encoded as text. Parse it before
  // applying key-based redaction, and keep ordinary text verbatim.
  if (/^\s*[\[{]/.test(text)) {
    try { return JSON.parse(text); } catch { /* unstructured text */ }
  }
  return text;
}

type SessionEventLike = {
  type: string;
  [key: string]: any;
};

export class ActivityRelay {
  private buffer = "";
  private readonly started = new Map<string, Record<string, unknown>>();

  constructor(
    private readonly sessionKey: string,
    private readonly emit: ActivityEmit,
    private readonly captureTools = false,
    private readonly now: () => Date = () => new Date(),
  ) {}

  handle(ev: SessionEventLike): void {
    if (ev.type === "message_update" && ev.assistantMessageEvent?.type === "text_delta") {
      this.pushText(String(ev.assistantMessageEvent.delta ?? ""));
      return;
    }
    if (ev.type === "message_end") {
      this.flushText();
      return;
    }
    if (ev.type === "tool_execution_start") {
      this.flushText();
      const tool = String(ev.toolName ?? "");
      const args = this.captureTools ? ev.args ?? {} : compactArgs(ev.args);
      this.started.set(String(ev.toolCallId ?? ""), args);
      this.send({
        kind: "tool_call",
        tool,
        tool_call_id: String(ev.toolCallId ?? ""),
        args,
        summary: this.captureTools ? "" : argsSummary(ev.args),
        ...(isHandoffTool(tool) ? { handoff: true } : {}),
      });
      return;
    }
    if (ev.type === "tool_execution_end") {
      const tool = String(ev.toolName ?? "");
      const callId = String(ev.toolCallId ?? "");
      const args = this.started.get(callId);
      this.started.delete(callId);
      this.send({
        kind: "tool_result",
        tool,
        tool_call_id: callId,
        ...(this.captureTools ? { result: auditResult(ev.result, Boolean(ev.isError)) } : { args }),
        summary: this.captureTools ? "" : resultSummary(ev.result),
        is_error: Boolean(ev.isError),
        ...(typeof ev.durationMs === "number" ? { duration_ms: Math.round(ev.durationMs) } : {}),
        ...(isHandoffTool(tool) ? { handoff: true } : {}),
      });
    }
  }

  /** Call once when the turn settles (ok or error). */
  finish(status: "ok" | "error", detail = ""): void {
    this.flushText();
    this.send({ kind: "turn_end", summary: clip(detail), is_error: status === "error" });
  }

  private pushText(delta: string): void {
    if (!delta) return;
    this.buffer += delta;
    const cut = this.buffer.lastIndexOf("\n\n");
    if (cut > 0) {
      this.sendText(this.buffer.slice(0, cut));
      this.buffer = this.buffer.slice(cut + 2);
    } else if (this.buffer.length >= TEXT_FLUSH_CHARS) {
      this.flushText();
    }
  }

  private flushText(): void {
    const text = this.buffer;
    this.buffer = "";
    this.sendText(text);
  }

  private sendText(text: string): void {
    const trimmed = text.trim();
    if (!trimmed) return;
    // Text keeps line breaks (markdown) but is bounded like other summaries.
    const bounded =
      trimmed.length > TEXT_FLUSH_CHARS ? `${trimmed.slice(0, TEXT_FLUSH_CHARS)}…` : trimmed;
    this.send({ kind: "text", summary: bounded });
  }

  private send(event: Omit<ActivityEvent, "session_key" | "ts">): void {
    this.emit({ session_key: this.sessionKey, ts: this.now().toISOString(), ...event });
  }
}
