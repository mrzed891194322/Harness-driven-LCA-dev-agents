/** Resolve a relative doc href against the currently previewed workspace path. */
export function resolveResultHref(currentPath: string, href: string): string | null {
  const target = href.trim().split("#")[0].split("?")[0];
  if (!target) return null;
  if (target.startsWith("workspace/")) return target;
  if (target.startsWith("/") || /^[a-z]+:/i.test(target)) return null;

  const baseParts = currentPath.split("/").filter(Boolean);
  if (baseParts.length) baseParts.pop();
  const stack = [...baseParts];
  for (const part of target.split("/")) {
    if (!part || part === ".") continue;
    if (part === "..") {
      if (stack.length) stack.pop();
      continue;
    }
    stack.push(part);
  }
  return stack.length ? stack.join("/") : null;
}

export type JsonSummary =
  | { kind: "object"; keys: number }
  | { kind: "array"; length: number }
  | { kind: "scalar"; type: string };

export function summarizeJson(value: unknown): JsonSummary {
  if (Array.isArray(value)) return { kind: "array", length: value.length };
  if (value && typeof value === "object") {
    return { kind: "object", keys: Object.keys(value as Record<string, unknown>).length };
  }
  if (value === null) return { kind: "scalar", type: "null" };
  return { kind: "scalar", type: typeof value };
}

export function parseJsonPreview(text: string): { ok: true; value: unknown } | { ok: false } {
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch {
    return { ok: false };
  }
}

function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" ? value as Record<string, unknown> : {};
}

/** Working drafts can be incomplete. Only show an adopted provider, never the first candidate. */
export function resultRow(value: unknown) {
  const item = record(value);
  const candidates = Array.isArray(item.candidates) ? item.candidates : [];
  const provider = item.selected == null ? {} : record(candidates.find(c => c?.id === item.selected));
  const traces = Array.isArray(item.trace) ? item.trace : [];
  const refs = traces.filter(t => t?.origin === "source" || t?.origin === "inventory")
    .map(t => t.ref).filter((ref): ref is string => typeof ref === "string" && !!ref);
  const amount = item.quantity == null && item.unit == null ? "—"
    : [item.quantity ?? "—", item.unit ?? "—"].join(" ");
  return {
    flow: String(item.flow ?? item.inventory_id ?? "—"),
    amount,
    selected: item.selected == null ? "" : String(item.selected),
    provider: String(provider.name ?? ""),
    state: String(item.state ?? "—"),
    reason: String(item.reason ?? ""),
    refs: [...new Set(refs)],
  };
}
