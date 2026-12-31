import assert from "node:assert/strict";
import test from "node:test";
import { compile } from "@earendil-works/pi-schema";
import { ActivityRelay, type ActivityEvent, isHandoffTool, modelDiagnostic } from "./activity.js";
import { redact } from "./injection.js";

test("harness_control send / deliver are the handoff (v6 D20)", () => {
  assert.ok(isHandoffTool("send"));
  assert.ok(isHandoffTool("deliver"));
  assert.ok(isHandoffTool("mcp__harness_control__send"));
  assert.ok(isHandoffTool("mcp__harness_control__deliver"));
  assert.ok(!isHandoffTool("mcp__harness_control__node_status"));
  assert.ok(!isHandoffTool("mcp__lca_harness__submit"));
  assert.ok(!isHandoffTool("send_draft"));
  assert.ok(!isHandoffTool("resend_x"));
});

test("audit tool pairs retain unabridged structured evidence but exclude binary and private data", () => {
  const events: ActivityEvent[] = [];
  const relay = new ActivityRelay("lca", e => events.push(redact(e, ["secret-value"])), true);
  const tool = { toolCallId: "call_1", toolName: "mcp__harness_control__edit" };
  const evidence = "陈述".repeat(400);
  relay.handle({ type: "message_update", assistantMessageEvent: { type: "thinking_delta", delta: "private-thought" } });
  relay.handle({ ...tool, type: "tool_execution_start", args: {
    changes: [{ value: evidence }], api_key: "sensitive-key", comment: "secret-value",
  } });
  relay.handle({ ...tool, type: "tool_execution_end", result: {
    details: { debug: "private-details" },
    content: [
      { type: "text", text: JSON.stringify({ note: evidence, password: "private-pass" }) },
      { type: "image", data: "private-bytes" },
    ],
  }, durationMs: 25, isError: true });
  assert.equal(events.length, 2);
  assert.deepEqual(events[0].args?.changes, [{ value: evidence }]);
  assert.equal(events[1].tool_call_id, events[0].tool_call_id);
  assert.equal(events[1].duration_ms, 25);
  assert.equal(events[1].is_error, true);
  assert.deepEqual(events[1].result, [
    { note: evidence, password: "[REDACTED]" }, { type: "image", omitted: true },
  ]);
  assert.doesNotMatch(JSON.stringify(events), /private-|sensitive-key|secret-value/);
});

test("schema failures give one fixed response without echoing the patch", () => {
  const events: ActivityEvent[] = [];
  const relay = new ActivityRelay("lca", event => events.push(event), true);
  const text = 'Validation failed for tool "mcp__harness_control__edit":\n  - changes.3.value2: unknown field\n\nReceived arguments:\n' + "private-data".repeat(6000);
  relay.handle({ type: "tool_execution_end", toolName: "mcp__harness_control__edit",
    toolCallId: "call_2", result: { content: [{ type: "text", text }] }, isError: true });
  assert.equal(modelDiagnostic(text), "请删去未定义参数 changes[3].value2。");
  assert.deepEqual(events[0].result, {
    ok: false, code: "invalid_arguments", error: "请删去未定义参数 changes[3].value2。",
  });
  assert.doesNotMatch(JSON.stringify(events), /private-data/);
});

test("short corrections and permission refusals stay distinct", () => {
  assert.ok(isHandoffTool("mcp__workflow__deliver"));
  const missing = "Validation failed for tool edit:\n  - items.0: must have required property 'unit'\n\nReceived arguments:\nprivate";
  assert.equal(modelDiagnostic(missing), "请补填 items[0].unit。");
  assert.equal(modelDiagnostic(missing.replace("items.0", "rows.2").replace("unit", "reason")), "请补填 rows[2].reason。");
  assert.equal(modelDiagnostic(JSON.stringify({error:"数量未核实。",tips:"请核对 ref。"})), "数量未核实。 请核对 ref。");
  assert.equal(modelDiagnostic(JSON.stringify({error:"hidden",code:"permission_denied",tips:"hidden"})), "当前角色无权限。");
});

test("only an enabled help operation can suggest a page for the failing tool", () => {
  const tool = "mcp__calculation__evaluate";
  const failure = { error: "缺少变量。", help: { tool: "calculation", topic: "variables" } };
  const text = JSON.stringify(failure);
  assert.equal(modelDiagnostic(text, tool), '缺少变量。 可查 workflow.help(tool="calculation", topic="variables")。');
  assert.equal(modelDiagnostic(text), failure.error);
  assert.equal(modelDiagnostic(text, "mcp__schema__edit"), failure.error);
  assert.equal(modelDiagnostic(text.replace("variables", "../file"), tool), failure.error);
  assert.equal(modelDiagnostic(JSON.stringify({ ...failure, code: "permission_denied" }), tool), "当前角色无权限。");
});

function sdkValidationError(tool: string, schema: object, args: unknown): string {
  const result = compile(schema).validate(args);
  assert.equal(result.ok, false);
  const errors = result.errors.map((error) => {
    const path = error.path === ""
      ? "root"
      : error.path.slice(1).split("/").map((part) => part.replace(/~1/g, "/").replace(/~0/g, "~")).join(".");
    return `  - ${path}: ${error.message}`;
  }).join("\n");
  return `Validation failed for tool "${tool}":\n${errors}\n\nReceived arguments:\n${JSON.stringify(args)}`;
}

test("pi-schema 1.6.1 validation errors produce actionable Chinese diagnostics", () => {
  const missing = sdkValidationError("mcp__schema__edit", {
    type: "object",
    properties: {
      items: {
        type: "array",
        items: {
          type: "object",
          properties: { activity_ref: { type: "string" }, factor_ref: { type: "string" } },
          required: ["activity_ref", "factor_ref"],
          additionalProperties: false,
        },
      },
    },
    required: ["items"],
    additionalProperties: false,
  }, { items: [{ factor_ref: "S1#L2" }] });
  assert.equal(modelDiagnostic(missing), "请补填 items[0].activity_ref。");
  assert.doesNotMatch(modelDiagnostic(missing), /S1#L2|Received arguments|factor_ref.:/);

  const unknown = sdkValidationError("mcp__schema__edit", {
    type: "object",
    properties: { note_id: { type: "string" } },
    additionalProperties: false,
  }, { note_id: "n1", extra: "secret-patch" });
  assert.equal(modelDiagnostic(unknown), "请删去未定义参数 extra。");
  assert.doesNotMatch(modelDiagnostic(unknown), /secret-patch/);

  const empty = sdkValidationError("mcp__schema__edit", {
    type: "object",
    properties: {
      items: {
        type: "array",
        items: {
          type: "object",
          properties: { missing: { type: "string", pattern: "\\S" }, ref: { type: "string", pattern: "\\S" } },
          additionalProperties: false,
        },
      },
      remove_id: { type: "string", minLength: 1 },
    },
    additionalProperties: false,
  }, { items: [{ missing: "" }], remove_id: "" });
  assert.match(modelDiagnostic(empty), /不能为空字符串/);
  assert.doesNotMatch(modelDiagnostic(empty), /可选参数|请直接省略|不使用时请省略/);
  assert.doesNotMatch(modelDiagnostic(empty), /参数不符合工具定义/);

  const enumerated = sdkValidationError("mcp__schema__edit", {
    type: "object",
    properties: { exchange: { enum: ["external_input", "external_output", "waste_output"] } },
    additionalProperties: false,
  }, { exchange: "input" });
  assert.match(modelDiagnostic(enumerated), /exchange 请从 \[.*external_input.*\] 中选择。/);

  const typed = sdkValidationError("mcp__schema__edit", {
    type: "object",
    properties: { value: { type: "number" } },
    additionalProperties: false,
  }, { value: "3" });
  assert.equal(modelDiagnostic(typed), "value 请传 number。");
  assert.doesNotMatch(modelDiagnostic(typed), /"3"/);

  const patterned = sdkValidationError("mcp__schema__edit", {
    type: "object",
    properties: { calculation_id: { type: "string", pattern: "^calc_[0-9a-f]{24}$" } },
    additionalProperties: false,
  }, { calculation_id: "calc_bad" });
  assert.match(modelDiagnostic(patterned), /calculation_id 格式不符/);
  assert.doesNotMatch(modelDiagnostic(patterned), /可选参数|请直接省略|不使用时请省略/);
});
