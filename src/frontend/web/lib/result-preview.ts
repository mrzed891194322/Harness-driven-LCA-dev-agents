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

function rowItems(data: unknown) {
  const items = record(record(data).data).items;
  return Array.isArray(items) ? items.map(record) : [];
}

function itemLabel(item: Record<string, unknown>, id: string) {
  return text(item.flow) || text(item.name) || id;
}

function itemRefs(item: Record<string, unknown>) {
  const traces = Array.isArray(item.trace) ? item.trace : [];
  return [...new Set(traces.filter(trace => record(trace).origin !== "tool").map(trace => text(record(trace).ref)).filter(Boolean))];
}

export function readingChoices(value: unknown) {
  const item = record(value);
  const selection = record(item.selection);
  const traces = Array.isArray(item.trace) ? item.trace : [];
  const choices = traces.map(record).flatMap(trace => {
    const id = text(trace.evidence_id);
    const raw = record(trace.raw);
    return id ? [{ id, ref: text(trace.ref), amount: [raw.value ?? "—", text(raw.unit)].join(" ").trim() }] : [];
  });
  return { choices, selected: text(selection.selected), by: text(selection.by), reason: text(selection.reason) };
}

/** Parent rows for item-level revision. Location uses the stable item ID. */
export function parentItems(data: unknown) {
  return rowItems(data).flatMap(item => {
    const item_id = text(item.id);
    if (!item_id) return [];
    return [{
      item_id, label: itemLabel(item, item_id), quantity: item.quantity ?? null,
      unit: text(item.unit), refs: itemRefs(item), ...readingChoices(item),
    }];
  });
}

export type ItemDiff = {
  item_id: string; label: string; kind: "added" | "removed" | "changed";
  before: string; after: string; refs: string;
};

function amount(item: Record<string, unknown> | undefined) {
  if (!item) return "—";
  const value = item.quantity == null && !text(item.unit) ? "—" : [item.quantity ?? "—", text(item.unit) || "—"].join(" ");
  const selected = text(record(item.selection).selected);
  return selected ? value + " · " + selected : value;
}

/** Readable parent/child comparison. Differences are for reading, not delivery. */
export function itemDiffs(parent: unknown, current: unknown): ItemDiff[] {
  const before = new Map(rowItems(parent).flatMap(item => {
    const id = text(item.id); return id ? [[id, item] as const] : [];
  }));
  const after = new Map(rowItems(current).flatMap(item => {
    const id = text(item.id); return id ? [[id, item] as const] : [];
  }));
  const ids = [...new Set([...before.keys(), ...after.keys()])];
  return ids.flatMap(item_id => {
    const left = before.get(item_id);
    const right = after.get(item_id);
    const kind = !left ? "added" : !right ? "removed" : JSON.stringify(left) === JSON.stringify(right) ? null : "changed";
    if (!kind) return [];
    const row = right ?? left ?? {};
    return [{
      item_id, label: itemLabel(row, item_id), kind,
      before: amount(left), after: amount(right),
      refs: itemRefs(right ?? left ?? {}).join("；") || "—",
    }];
  });
}

function text(value: unknown) {
  return typeof value === "string" ? value.trim() : "";
}

function formattedAmount(item: Record<string, unknown>) {
  return item.quantity == null && item.unit == null ? "—"
    : [item.quantity ?? "—", item.unit ?? "—"].join(" ");
}

function selectedCandidate(item: Record<string, unknown>) {
  const candidates = Array.isArray(item.candidates) ? item.candidates : [];
  return item.selected == null ? {} : record(candidates.find(c => c?.id === item.selected));
}

/** Working drafts can be incomplete. Show the selected candidate without implying eligibility. */
export function resultRow(value: unknown) {
  const item = record(value);
  const provider = selectedCandidate(item);
  const traces = Array.isArray(item.trace) ? item.trace : [];
  const refs = traces.filter(t => t?.origin === "source" || t?.origin === "inventory")
    .map(t => t.ref).filter((ref): ref is string => typeof ref === "string" && !!ref);
  return {
    flow: String(item.flow ?? item.inventory_id ?? "—"),
    amount: formattedAmount(item),
    selected: item.selected == null ? "" : String(item.selected),
    provider: String(provider.name ?? ""),
    state: String(item.state ?? "—"),
    reason: String(item.reason ?? ""),
    refs: [...new Set(refs)],
  };
}

/** Only a committed, corresponding accounting entry can confirm a draft decision. */
export function mappingPreview(data: Record<string, unknown>, version?: { accounting?: unknown }) {
  if (data.type === "mapping@1" || data.type === "mapping@2") {
    return { type: data.type, legacy: true as const };
  }
  if (data.type !== "mapping@3" && data.type !== "mapping@4" && data.type !== "model@1") return null;
  const entries = new Map<string, Record<string, unknown> | null>();
  if (Array.isArray(version?.accounting)) {
    for (const entry of version.accounting) {
      const id = record(entry).id;
      if (typeof id === "string" && id.trim()) entries.set(id, entries.has(id) ? null : entry);
    }
  }
  const items = record(data.data).items;
  const rows = (Array.isArray(items) ? items : []).map(value => {
    const row = record(value);
    const adoption = record(row.adoption);
    const choice = selectedCandidate(row);
    const entry = typeof row.id === "string" ? entries.get(row.id) : null;
    const conversion = record(row.conversion);
    const amount = row.conversion == null ? row : conversion;
    const providerReceipt = text(adoption.provider_receipt_id);
    const calculationReceipt = text(conversion.calculation_id);
    const traceReceipts = Array.isArray(row.trace) ? row.trace.map(t => text(t?.calculation_id)) : [];
    const selected = row.state === "matched" || row.state === "proxy";
    const basisKnown = adoption.basis === "same" ? row.conversion == null
      : adoption.basis === "converted" && !!calculationReceipt;
    const fulfillment = text(adoption.fulfillment);
    const scopeVerified = data.type === "mapping@3" || fulfillment === "not_required" ||
      (fulfillment === "included" && text(adoption.scope_quote)) ||
      (fulfillment === "separate" && text(adoption.covered_by) && adoption.covered_by !== row.id &&
        !!entries.get(text(adoption.covered_by)));
    const ready = selected && scopeVerified && adoption.status === "ready" && adoption.boundary === "clear" &&
      adoption.transport_review !== "unresolved" && basisKnown && text(adoption.basis_quote);
    const confirmed = ready && entry && providerReceipt && entry.provider_receipt_id === providerReceipt &&
      text(choice.flow_id) && entry.flow_id === choice.flow_id && entry.process_id === row.selected &&
      text(amount.unit) && entry.unit === amount.unit && choice.unit === amount.unit &&
      Number.isFinite(amount.quantity) && entry.quantity === amount.quantity;
    return {
      status: !selected ? "inactive" : !version ? "draft" : confirmed ? "ready"
        : adoption.status === "held" ? "held" : "unconfirmed",
      includedAmount: confirmed ? formattedAmount(amount) : "",
      basis: text(adoption.basis), basisReason: text(adoption.basis_reason), basisQuote: text(adoption.basis_quote),
      fulfillment, coveredBy: text(adoption.covered_by), scopeQuote: text(adoption.scope_quote),
      boundary: text(adoption.boundary), boundaryReason: text(adoption.boundary_reason),
      related: Array.isArray(adoption.related_ids) ? adoption.related_ids.map(text).filter(Boolean) : [],
      transport: text(adoption.transport_review),
      providerReceipt, calculationReceipts: [...new Set([calculationReceipt, ...traceReceipts].filter(Boolean))],
      formula: text(conversion.formula),
    };
  });
  const ref = record(data.reference_flow);
  return {
    type: data.type, legacy: false as const, rows,
    reference: text(ref.name) ? { name: text(ref.name), amount: formattedAmount(ref), ref: text(ref.ref) } : null,
    ready: rows.filter(row => row.status === "ready").length,
    held: rows.filter(row => row.status === "held" || row.status === "unconfirmed").length,
  };
}

/** Separate a provider decision, an archived model readback and a baseline solve. */
export function modelPreview(data: Record<string, unknown>, version?: { build?: unknown; systems?: unknown }) {
  if (data.type !== "model@1") return null;
  const system = record(data.product_system);
  const systemId = text(system.product_system_id);
  const graph = record(system.graph);
  const processIds = record(system.process_ids);
  const build = record(version?.build);
  const built = !!systemId && graph.status === "success" && build.status === "verified" &&
    record(build.product_system).product_system_id === systemId;
  const solver = record(data.solver);
  const receiptId = text(solver.system_receipt_id);
  const receipt = record(record(version?.systems)[receiptId]);
  const solved = built && !!receiptId && build.system_receipt_id === receiptId && solver.product_system_id === systemId &&
    receipt.product_system_id === systemId && receipt.operation === "solve_system" &&
    receipt.system_receipt_id === receiptId && receipt.ok === true;
  const exchanges = new Map<string, Record<string, unknown> | null>();
  if (built && Array.isArray(system.exchanges)) {
    for (const raw of system.exchanges) {
      const ex = record(raw);
      const id = text(ex.id);
      if (id) exchanges.set(id, exchanges.has(id) ? null : ex);
    }
  }
  return {
    systemId, built, solved, receiptId: solved ? receiptId : "",
    processes: Object.keys(processIds).length,
    readback(value: unknown) {
      const row = record(value);
      const ex = exchanges.get(text(row.id));
      const process = text(row.process);
      if (!ex || !process || !text(ex.process_id) || processIds[process] !== ex.process_id) return null;
      return { amount: formattedAmount(ex), exchange: String(ex.exchange_id), details: ex };
    },
  };
}

/** Summarise independent record collections without branching on a workflow name.
 * Keep evidence and full nested values available in the JSON viewer. */
export function resultTables(data: Record<string, unknown>, limit = 50) {
  const compact = (value: unknown): string => {
    if (value == null) return "—";
    if (typeof value !== "object") return String(value);
    if (Array.isArray(value)) return "[" + value.length + "]";
    const obj = record(value);
    if (Object.hasOwn(obj, "quantity")) return formattedAmount(obj);
    if (obj.calculation_id) return String(obj.calculation_id);
    return "…";
  };
  const tables: { key: string; columns: string[]; rows: string[][]; total: number }[] = [];
  for (const [key, value] of Object.entries(data)) {
    if (!Array.isArray(value) || !value.length) continue;
    const rows = value.slice(0, limit);
    if (!rows.every(row => row && typeof row === "object" && !Array.isArray(row))) continue;
    const columns = [...new Set(rows.flatMap(row => Object.keys(row)))];
    if (!columns.length) continue;
    tables.push({ key, columns, total: value.length,
      rows: rows.map(row => columns.map(field => compact(Object.hasOwn(row, field) ? row[field] : null))) });
  }
  return tables;
}

/** Separate review activity from an opinion on the exact delivered revision. */
export function reviewCoverage(raw: unknown, reason?: unknown) {
  const entries = (Array.isArray(raw) ? raw : []).map(record).map(entry => ({
    same: entry.same_revision === true,
    revision: typeof entry.revision === "number" ? entry.revision : null,
    actor: text(entry.actor),
    verdict: text(entry.verdict),
    note: text(entry.note),
    scope: text(entry.scope),
    items: Array.isArray(entry.item_ids) ? entry.item_ids.map(text).filter(Boolean) : [],
  }));
  const same = entries.filter(e => e.same).length;
  const unreviewedReason = entries.length && !same && typeof reason === "string" ? reason.trim() : "";
  return { entries, same, unreviewedReason };
}

/** Keep auxiliary evidence separate from adopted results, including in old archives. */
export function calculationCounts(version: unknown) {
  const manifest = record(version);
  function count(raw: unknown) {
    const summary = summarizeJson(raw);
    return summary.kind === "object" ? summary.keys : 0;
  }
  return {
    adopted: count(manifest.calculations),
    supporting: count(manifest.supporting_calculations),
    unresolved: count(manifest.unresolved_calculations),
  };
}

/** A subtotal must remain identifiable even when the caller only renders a summary. */
export function metricSummary(data: Record<string, unknown>) {
  const m = record(data.metric);
  const subtotal = m.subtotal != null;
  const value = record(subtotal ? m.subtotal : m.total);
  if (!Number.isFinite(value.quantity) || (subtotal && m.total != null)) return null;
  const excluded = record(m.subtotal_scope).excluded;
  return {
    label: text(m.label), amount: formattedAmount(value), subtotal,
    missing: subtotal && Array.isArray(excluded) ? excluded.map(text).filter(Boolean) : [],
    remainder: m.unallocated == null ? "" : formattedAmount(record(m.unallocated)),
  };
}
