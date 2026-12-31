/**
 * End-of-turn guard. Only a durable receipt from the protected controller ends an agent turn
 * normally. pi 1.3.0: `agent_before_settle` handlers return BoundaryResult `{ entries?, continue? }`;
 * returning `continue: true` with a custom_message entry makes pi run one more provider request.
 */
import fs from "node:fs";

import { isHandoffTool } from "./activity.js";
import { stableToolInputFingerprint } from "./tool_call_fingerprint.js";

export interface SettlePolicy {
  submit_file: string;
  max_nudges: number;
  max_turns: number;
  timeout_min: number;
  /** submit_rejections.jsonl of this node+agent (one line per rejected submit). */
  rejections_file?: string;
  /** Rejected submits on this node before it fails with too_many_rejections. */
  max_rejections: number;
  nudge_text?: string;
  /** Optional early reminder. It never blocks tools or extends the turn budget. */
  budget_hint?: string;
  /** Provider errors (stopReason "error", e.g. "Connection error.") retried per host turn, with these waits (s). */
  model_retry_delays_s: number[];
  node?: string;
  agent?: string;
  /** Legacy host flag; settle sessions always require submit. */
  require_submit?: boolean;
  /**
   * When true (T2/T3 01 and 04): at turn == max_turns, natural provider stop may end;
   * stopReason "toolUse" at the budget boundary aborts. No further provider turn is opened.
   */
  max_turns_allow_terminal_turn?: boolean;
  /** Consecutive identical tool+args calls before abort. 0 = off. Default 3 from host. */
  same_tool_limit?: number;
}

export interface SettleSummary {
  submitted: boolean;
  nudges: number;
  turns: number;
  abort_reason: "" | "max_turns" | "timeout" | "too_many_rejections" | "model_error" | "same_tool_limit";
  model_errors: number;
  rejections: number;
  log: { ts: string; kind: string; detail?: string; phase?: "soft" | "hard" }[];
}

/** Pi assistantMessage.stopReason values that end work without requesting another provider turn. */
export const NATURAL_ASSISTANT_STOP_REASONS = new Set(["stop"]);

export function isNaturalAssistantStop(stopReason: string | undefined): boolean {
  return NATURAL_ASSISTANT_STOP_REASONS.has(stopReason ?? "");
}

type SoftHintPart = { type?: string; text?: string };

/** Append the 4th-repeat soft warning to the latest error tool result the model will see. */
export function appendSoftLimitHint<T extends object>(messages: T[], hint: string): T[] {
  if (!hint) return messages;
  let last = -1;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i] as { role?: string; isError?: boolean };
    if (message?.role === "toolResult" && message?.isError) {
      last = i;
      break;
    }
  }
  if (last < 0) return messages;
  return messages.map((message, index) => {
    if (index !== last) return message;
    const current = message as { content?: unknown };
    const content: SoftHintPart[] = Array.isArray(current.content)
      ? [...(current.content as SoftHintPart[])]
      : [];
    const textAt = content.findIndex((part) => part?.type === "text");
    if (textAt >= 0) {
      const part = content[textAt] ?? {};
      content[textAt] = { ...part, text: `${String(part.text ?? "")}\n${hint}` };
    } else {
      content.push({ type: "text", text: hint });
    }
    return { ...message, content } as T;
  });
}

export function settlePolicyOf(turnContext: Record<string, unknown> | undefined): SettlePolicy | null {
  const raw = turnContext?.settle as Partial<SettlePolicy> | undefined;
  if (!raw || typeof raw.submit_file !== "string" || !raw.submit_file) return null;
  return {
    submit_file: raw.submit_file,
    max_nudges: Number(raw.max_nudges ?? 2),
    max_turns: Number(raw.max_turns ?? 80),
    timeout_min: Number(raw.timeout_min ?? 120),
    rejections_file: typeof raw.rejections_file === "string" ? raw.rejections_file : undefined,
    max_rejections: Number(raw.max_rejections ?? 5),
    nudge_text: raw.nudge_text,
    budget_hint: typeof raw.budget_hint === "string" ? raw.budget_hint : undefined,
    node: typeof raw.node === "string" ? raw.node : undefined,
    agent: typeof raw.agent === "string" ? raw.agent : undefined,
    model_retry_delays_s: Array.isArray(raw.model_retry_delays_s) ? raw.model_retry_delays_s.map(Number) : [10, 30, 60],
    require_submit: raw.require_submit !== false,
    max_turns_allow_terminal_turn: raw.max_turns_allow_terminal_turn === true,
    same_tool_limit: Number(raw.same_tool_limit ?? 0),
  };
}

export class SettleGuard {
  private nudges = 0;
  private turns = 0;
  private abortReason: SettleSummary["abort_reason"] = "";
  private timer: NodeJS.Timeout | null = null;
  private log: SettleSummary["log"] = [];
  private seenRejections = 0;
  private modelErrors = 0;
  private lastToolFp = "";
  private sameToolStreak = 0;
  private failedTools = 0;
  private warnedFailures = false;
  private warnedBudget = false;
  /** Live listener for each log entry (I-31): pi-runtime streams it to the host as it happens. */
  notify: ((entry: { ts: string; kind: string; detail?: string; phase?: "soft" | "hard" }) => void) | null = null;
  private lastError = "";
  private lastToolErrorFp = "";
  private lastToolError = "";
  private handoffRequested = false;

  /** Called after a tool has settled. The durable commit, not model text, is authoritative.
   * Request abort synchronously; never await session.abort inside an SDK hook (it waits
   * for this very hook to finish). session.prompt remains the outer idle barrier.
   */
  onToolResult(abort: () => void): void {
    if (!this.submitted() || this.handoffRequested) return;
    this.handoffRequested = true;
    this.clear();
    this.note("handoff", "accepted submit: ending host turn");
    abort();
  }

  constructor(
    private policy: SettlePolicy,
    private exists: (file: string) => boolean = (f) => fs.existsSync(f),
    private countLines: (file: string) => number = (f) => {
      try {
        return fs.readFileSync(f, "utf8").split("\n").filter((l) => l.trim()).length;
      } catch {
        return 0;
      }
    },
    private sleep: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
  ) {}

  /** Rejected submits recorded for this node+agent so far (all rounds). */
  rejections(): number {
    return this.policy.rejections_file ? this.countLines(this.policy.rejections_file) : 0;
  }

  private tooManyRejections(): boolean {
    return this.policy.max_rejections > 0 && this.rejections() >= this.policy.max_rejections && !this.submitted();
  }

  /** Start of one host turn (session.run_turn): reset counters, arm the wall clock. */
  begin(abort: () => void): void {
    this.nudges = 0;
    this.turns = 0;
    this.abortReason = "";
    this.log = [];
    this.modelErrors = 0;
    this.lastError = "";
    this.lastToolErrorFp = "";
    this.lastToolError = "";
    this.handoffRequested = false;
    this.lastToolFp = "";
    this.sameToolStreak = 0;
    this.failedTools = 0;
    this.warnedFailures = false;
    this.warnedBudget = false;
    this.seenRejections = this.rejections();
    this.clear();
    const ms = this.policy.timeout_min * 60_000;
    if (ms > 0 && Number.isFinite(ms)) {
      this.timer = setTimeout(() => this.abort("timeout", abort), ms);
      this.timer.unref?.();
    }
  }

  clear(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }

  private note(kind: string, detail?: string, extra: { phase?: "soft" | "hard" } = {}): void {
    const entry = { ts: new Date().toISOString(), kind, detail, ...extra };
    this.log.push(entry);
    try {
      this.notify?.(entry);
    } catch {
      // streaming is best effort; the entry is still in the summary log
    }
  }

  /** Consecutive identical tool calls (name+args). Returns block reason when limit hit. */
  onToolCall(
    toolName: string,
    input: Record<string, unknown>,
    abort?: () => void,
  ): { block: true; reason: string; phase?: "soft" | "hard" } | undefined {
    if (this.submitted()) {
      this.onToolResult(abort ?? (() => {}));
      return { block: true, reason: "accepted submit: host handoff" };
    }
    if (isHandoffTool(toolName)) {
      this.lastToolFp = "";
      this.sameToolStreak = 0;
      return undefined;
    }
    const limit = this.policy.same_tool_limit ?? 0;
    if (!limit || limit < 1) return undefined;
    const fp = this.toolFingerprint(toolName, input);
    if (fp === this.lastToolFp) this.sameToolStreak += 1;
    else {
      this.lastToolFp = fp;
      this.sameToolStreak = 1;
    }
    if (this.sameToolStreak > limit) {
      const reason = `same_tool_limit: 连续 ${this.sameToolStreak} 次相同工具调用（${toolName}）`;
      this.abort("same_tool_limit", abort ?? (() => {}), reason);
      this.note("same_tool_limit", reason, { phase: "hard" });
      return { block: true, reason, phase: "hard" };
    }
    if (this.sameToolStreak === limit) {
      const prior =
        this.lastToolErrorFp === fp && this.lastToolError
          ? ` 上一条报错：${this.lastToolError}`
          : "";
      const reason =
        `same_tool_limit_soft: 连续 ${this.sameToolStreak} 次提交完全相同的参数调用 ${toolName}，本次未执行。` +
        "再发相同参数将中止本回合：请对照上一条报错修改参数、改用 schema.inspect / schema.read 核对结构，或调用获准的协作/暂停操作。" +
        prior;
      this.note("same_tool_limit", reason, { phase: "soft" });
      return { block: true, reason, phase: "soft" };
    }
    return undefined;
  }

  private toolFingerprint(toolName: string, input: Record<string, unknown>): string {
    try {
      return `${toolName}:${stableToolInputFingerprint(input)}`;
    } catch {
      return `${toolName}:[unstringifiable]`;
    }
  }

  /** Remember the latest concrete tool error so the soft limit can quote it. */
  noteToolError(toolName: string, input: Record<string, unknown>, errorText: string): void {
    const text = errorText.replace(/\s+/g, " ").trim();
    if (!text) return;
    this.lastToolErrorFp = this.toolFingerprint(toolName, input);
    this.lastToolError = text.length > 180 ? `${text.slice(0, 177)}...` : text;
  }

  /** Client-side schema validation never reaches tool_call; count those repeats too. */
  noteClientValidation(
    toolName: string,
    input: Record<string, unknown>,
    abort?: () => void,
    errorText?: string,
  ): { block: true; reason: string; phase?: "soft" | "hard" } | undefined {
    if (errorText) this.noteToolError(toolName, input, errorText);
    return this.onToolCall(toolName, input, abort);
  }

  private abort(reason: "max_turns" | "timeout" | "too_many_rejections" | "same_tool_limit", abort: () => void, detail?: string): void {
    if (this.abortReason) return;
    this.abortReason = reason;
    this.note("abort", detail || reason);
    try {
      abort();
    } catch {
      // abort is best effort; the reason is recorded either way
    }
  }

  onTurnEnd(abort: () => void, message?: { stopReason?: string; errorMessage?: string }): void {
    this.lastError = message?.stopReason === "error" ? message.errorMessage || "provider error" : "";
    // Q1: a failed model request is a network problem, not agent work: it does not count toward max_turns.
    if (!this.lastError) this.turns += 1;
    const stopReason = message?.stopReason ?? "";
    if (this.tooManyRejections()) this.abort("too_many_rejections", abort);
    else if (!this.submitted()) {
      if (this.policy.max_turns_allow_terminal_turn) {
        if (this.turns > this.policy.max_turns) {
          this.abort("max_turns", abort);
        } else if (this.turns >= this.policy.max_turns) {
          if (stopReason === "toolUse") {
            this.abort("max_turns", abort, "max_turns: budget exhausted; toolUse blocked");
          } else if (!isNaturalAssistantStop(stopReason)) {
            const label = stopReason ? stopReason : "(missing)";
            this.abort("max_turns", abort, `max_turns: non-natural stopReason ${label}`);
          }
        }
      } else if (this.turns >= this.policy.max_turns) {
        this.abort("max_turns", abort);
      }
    }
  }

  submitted(): boolean {
    return this.exists(this.policy.submit_file);
  }

  /** Called after turn_end, with the SDK's finalized results including validation failures.
   * Only add context to an already active segment. No continue, retry or dispatch. */
  earlyHint(results: ReadonlyArray<{ isError: boolean }>): string | undefined {
    if (!this.policy.budget_hint || !results.length || this.abortReason || this.submitted()) return;
    for (const result of results) this.failedTools = result.isError ? this.failedTools + 1 : 0;
    const remaining = this.policy.max_turns - this.turns;
    if (remaining <= 0) return;
    const nearEnd = !this.warnedBudget && remaining <= Math.ceil(this.policy.max_turns / 5);
    const stalled = !this.warnedFailures && this.failedTools >= 3;
    if (!nearEnd && !stalled) return;
    this.warnedBudget ||= nearEnd;
    this.warnedFailures ||= stalled;
    this.note("budget_hint", nearEnd ? "low_budget" : "tool_errors", { phase: "soft" });
    const why = stalled ? "工具连续多次失败，" : "";
    return `${why}本回合最多还可请求模型 ${remaining} 次，${this.policy.budget_hint}`;
  }

  /** agent_before_settle handler body. */
  async beforeSettle(): Promise<{ entries?: any[]; continue?: boolean } | undefined> {
    if (this.abortReason || this.submitted()) return undefined;
    if (this.lastError) {
      // A provider error is not a missing submit: retry after a wait without spending a nudge.
      const err = this.lastError;
      this.lastError = "";
      const delays = this.policy.model_retry_delays_s;
      if (this.modelErrors >= delays.length) {
        this.abortReason = "model_error";
        const who = [this.policy.node, this.policy.agent].filter(Boolean).join(" / ") || "当前节点";
        // Q14: retries exhausted -> one clear Chinese error (node, retry count, last error) in events and UI.
        this.note("abort", `model_error: ${who} 的模型请求重试 ${delays.length} 次后仍失败，节点停止。最后一次错误：${err}`);
        return undefined;
      }
      const wait = delays[this.modelErrors];
      this.modelErrors += 1;
      this.note("model_retry", `${this.modelErrors}/${delays.length} after ${wait}s: ${err}`);
      await this.sleep(wait * 1000);
      // Cancellation/commit may arrive while waiting; never revive an aborted segment.
      if (this.abortReason || this.submitted()) return undefined;
      return {
        entries: [{ type: "custom_message", customType: "workflow_nudge", content: `上一次模型请求失败（${err}）。从中断处继续，按当前角色的工具权限和任务说明操作。`, display: true }],
        continue: true,
      };
    }
    if (
      this.policy.max_turns_allow_terminal_turn &&
      this.turns >= this.policy.max_turns &&
      !this.submitted()
    ) {
      // Budget turn already counted. Do not nudge or retry into turn max+1.
      this.note("no_submit", "max_turns: natural end at budget; no further provider turn");
      return undefined;
    }
    if (this.tooManyRejections()) {
      this.abortReason = "too_many_rejections";
      this.note("abort", "too_many_rejections");
      return undefined;
    }
    const now = this.rejections();
    if (now > this.seenRejections) {
      // A rejected submit is not a missing submit: remind without spending a nudge.
      this.seenRejections = now;
      this.note("rejected_retry", `rejections=${now}/${this.policy.max_rejections}`);
      return {
        entries: [{ type: "custom_message", customType: "workflow_nudge", content: `操作未被接收（${now}/${this.policy.max_rejections} 次）。查看工具返回的错误，按当前角色权限自行决定如何继续。`, display: true }],
        continue: true,
      };
    }
    if (this.nudges >= this.policy.max_nudges) {
      this.note("no_submit", `nudges=${this.nudges}`);
      return undefined;
    }
    this.nudges += 1;
    this.note("nudge", String(this.nudges));
    const text =
      this.policy.nudge_text ||
      `尚未收到本轮回执（第 ${this.nudges}/${this.policy.max_nudges} 次提醒）。请按当前岗位说明选择获准的结束动作。`;
    return {
      entries: [{ type: "custom_message", customType: "workflow_nudge", content: text, display: true }],
      continue: true,
    };
  }

  summary(): SettleSummary {
    return {
      submitted: this.submitted(),
      nudges: this.nudges,
      turns: this.turns,
      abort_reason: this.abortReason,
      rejections: this.rejections(),
      model_errors: this.modelErrors,
      log: [...this.log],
    };
  }
}
