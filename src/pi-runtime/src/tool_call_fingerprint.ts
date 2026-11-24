/** Stable JSON-like fingerprint for same_tool_limit (full nested values, sorted object keys). */

export function stableToolInputFingerprint(value: unknown): string {
  if (value === null) return "null";
  if (value === undefined) return "undefined";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return JSON.stringify(value);
  }
  if (typeof value === "bigint") return `bigint:${value.toString()}`;
  if (typeof value === "symbol") return `symbol:${String(value)}`;
  if (typeof value === "function") {
    const fn = value as { name?: string };
    return `function:${fn.name || "anonymous"}`;
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableToolInputFingerprint(item)).join(",")}]`;
  }
  if (typeof value === "object") {
    const obj = value as Record<string, unknown>;
    const keys = Object.keys(obj).sort();
    return `{${keys.map((k) => `${JSON.stringify(k)}:${stableToolInputFingerprint(obj[k])}`).join(",")}}`;
  }
  return JSON.stringify(String(value));
}