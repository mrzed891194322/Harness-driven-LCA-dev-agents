/**
 * Coerce LLM-stringified JSON arrays before tool schema validation.
 *
 * Tongji/Qwen (and similar) often send array fields as a JSON string, e.g.
 * artifacts: '["path"]' instead of ["path"]. pi-ai validateToolArguments rejects
 * that before the call reaches MCP (FastMCP pre_parse never runs). The intended
 * hook is ToolDefinition.prepareArguments — same pattern as built-in edit.edits.
 *
 * Only fields whose JSON Schema allows type "array" are coerced, and only when
 * the value is a string that JSON.parse-s to an Array. Pure string fields
 * (write/edit content) are left alone.
 */

type JsonSchema = {
  type?: string | string[];
  properties?: Record<string, JsonSchema>;
  required?: string[];
  anyOf?: JsonSchema[];
  oneOf?: JsonSchema[];
  allOf?: JsonSchema[];
  items?: JsonSchema | JsonSchema[];
  enum?: unknown[];
  minLength?: number;
  pattern?: string;
};

export function schemaAllowsArray(schema: unknown): boolean {
  if (!schema || typeof schema !== "object") return false;
  const s = schema as JsonSchema;
  const types = Array.isArray(s.type) ? s.type : s.type ? [s.type] : [];
  if (types.includes("array")) return true;
  for (const key of ["anyOf", "oneOf", "allOf"] as const) {
    const alts = s[key];
    if (Array.isArray(alts) && alts.some(schemaAllowsArray)) return true;
  }
  return false;
}

/** If value is a string that parses as a JSON array, return that array; else value unchanged. */
export function tryParseJsonArray(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const trimmed = value.trim();
  if (!trimmed.startsWith("[")) return value;
  try {
    const parsed = JSON.parse(trimmed) as unknown;
    return Array.isArray(parsed) ? parsed : value;
  } catch {
    return value;
  }
}

/**
 * In-place (and returns) coercion of stringified arrays on object args, guided by
 * the tool's JSON Schema / TypeBox parameters. Non-objects are returned as-is.
 */
export function coerceStringifiedArrayArgs(args: unknown, parameters: unknown): unknown {
  if (!args || typeof args !== "object" || Array.isArray(args)) return args;
  const props = (parameters as JsonSchema | null | undefined)?.properties;
  if (!props) return args;
  const out = args as Record<string, unknown>;
  for (const [key, propSchema] of Object.entries(props)) {
    if (!(key in out)) continue;
    if (!schemaAllowsArray(propSchema)) continue;
    const next = tryParseJsonArray(out[key]);
    if (next !== out[key]) out[key] = next;
  }
  return out;
}

function schemaTypes(schema: JsonSchema | undefined): string[] {
  if (!schema?.type) return [];
  return Array.isArray(schema.type) ? schema.type : [schema.type];
}

function resolveSchema(schema: JsonSchema | undefined, value: unknown): JsonSchema | undefined {
  if (!schema) return undefined;
  const alts = [...(schema.anyOf ?? []), ...(schema.oneOf ?? [])];
  if (!alts.length) return schema;
  if (Array.isArray(value)) {
    return alts.find((entry) => schemaTypes(entry).includes("array") || entry.items) ?? schema;
  }
  if (value && typeof value === "object") {
    return (
      alts.find((entry) => entry.properties || schemaTypes(entry).includes("object")) ?? schema
    );
  }
  if (typeof value === "string") {
    return alts.find((entry) => schemaTypes(entry).includes("string")) ?? schema;
  }
  return schema;
}

function isStringSchema(schema: JsonSchema | undefined): boolean {
  return schemaTypes(schema).includes("string");
}

/** Empty string is only omitted when the schema itself rejects "". */
function emptyStringForbidden(schema: JsonSchema | undefined): boolean {
  if (!schema) return false;
  if (typeof schema.minLength === "number" && schema.minLength >= 1) return true;
  return typeof schema.pattern === "string" && schema.pattern.includes("\\S");
}

function dropEmptyOptionalStrings(value: unknown, schema: JsonSchema | undefined): void {
  const resolved = resolveSchema(schema, value);
  if (!resolved) return;
  if (Array.isArray(value)) {
    const itemSchema = Array.isArray(resolved.items) ? undefined : resolved.items;
    if (!itemSchema) return;
    for (const entry of value) dropEmptyOptionalStrings(entry, itemSchema);
    return;
  }
  if (!value || typeof value !== "object") return;
  const props = resolved.properties;
  if (!props) return;
  const required = new Set(resolved.required ?? []);
  const obj = value as Record<string, unknown>;
  for (const key of Object.keys(obj)) {
    const prop = props[key];
    if (!prop) continue;
    const current = obj[key];
    const propResolved = resolveSchema(prop, current);
    if (
      !required.has(key) &&
      current === "" &&
      isStringSchema(propResolved) &&
      emptyStringForbidden(propResolved)
    ) {
      delete obj[key];
      continue;
    }
    dropEmptyOptionalStrings(current, prop);
  }
}

/**
 * Drop empty strings on optional string properties whose schema already forbids
 * "" (minLength >= 1 or a pattern containing \\S). Optional strings that allow
 * empty values, such as schema.inspect path="", stay unchanged. Required empty
 * strings stay so schema validation still intercepts them. Mutates object args
 * in place.
 */
export function dropOptionalEmptyStrings(args: unknown, parameters: unknown): unknown {
  dropEmptyOptionalStrings(args, parameters as JsonSchema | undefined);
  return args;
}

type ToolLike = {
  name: string;
  parameters: unknown;
  prepareArguments?: (args: unknown) => unknown;
};

type SessionLike = {
  getAllTools(): Array<{ name: string }>;
  getToolDefinition(name: string): ToolLike | undefined;
};

const FLAG = "__harnessArgCoerce";

function wrapPrepare(tool: ToolLike): boolean {
  if ((tool as Record<string, unknown>)[FLAG]) return false;
  const prior = tool.prepareArguments;
  tool.prepareArguments = (args: unknown) => {
    const base = typeof prior === "function" ? prior(args) : args;
    const coerced = coerceStringifiedArrayArgs(base, tool.parameters);
    return dropOptionalEmptyStrings(coerced, tool.parameters);
  };
  (tool as Record<string, unknown>)[FLAG] = true;
  return true;
}

/**
 * Attach prepareArguments coercion to every registered tool definition and to
 * the live AgentTool objects in the session registry (private _toolRegistry).
 * Safe to call repeatedly (e.g. after mcp_servers_change).
 */
export function installArgCoerceOnSession(session: SessionLike): number {
  let n = 0;
  for (const { name } of session.getAllTools()) {
    const def = session.getToolDefinition(name);
    if (def && wrapPrepare(def)) n += 1;
  }
  const registry = (session as { _toolRegistry?: Map<string, ToolLike> })._toolRegistry;
  if (registry) {
    for (const tool of registry.values()) {
      if (wrapPrepare(tool)) n += 1;
    }
  }
  return n;
}
