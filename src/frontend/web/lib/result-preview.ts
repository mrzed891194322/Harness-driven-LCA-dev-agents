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
