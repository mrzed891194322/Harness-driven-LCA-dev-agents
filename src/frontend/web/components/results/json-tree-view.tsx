"use client";

import { useMemo, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { parseJsonPreview, summarizeJson } from "../../lib/result-preview";
import { useLocale } from "../../lib/i18n/locale-context";

type Props = {
  text: string;
  /** Hide the summary toolbar; used for each JSONL line. */
  compact?: boolean;
  /** Collapsed by default when compact. */
  defaultOpen?: boolean;
};

const PAGE_SIZE = 40;
const PREVIEW_KEYS = ["item_id", "id", "name", "title", "path", "type", "unit", "quantity"];

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function clipString(value: string, max = 64): string {
  if (value.length <= max) return JSON.stringify(value);
  return `${JSON.stringify(value.slice(0, max))}…`;
}

function formatScalar(value: unknown): ReactNode {
  if (typeof value === "string") {
    return <span className="results-json-value is-string">{clipString(value)}</span>;
  }
  if (typeof value === "number") {
    return <span className="results-json-value is-number">{String(value)}</span>;
  }
  if (typeof value === "boolean") {
    return <span className="results-json-value is-boolean">{String(value)}</span>;
  }
  if (value === null) {
    return <span className="results-json-value is-null">null</span>;
  }
  return <span className="results-json-value">{String(value)}</span>;
}

/** Compact one-line preview for collapsed nodes. */
function collapsedHint(value: unknown): ReactNode {
  if (Array.isArray(value)) {
    if (!value.length) return <span className="results-json-hint">0</span>;
    const first = value[0];
    if (isPlainObject(first)) {
      const bits = PREVIEW_KEYS.filter((key) => key in first)
        .slice(0, 2)
        .map((key) => {
          const raw = first[key];
          const shown =
            typeof raw === "string"
              ? raw.length > 28
                ? `${raw.slice(0, 28)}…`
                : raw
              : String(raw);
          return `${key}=${shown}`;
        });
      return (
        <span className="results-json-hint">
          {value.length}
          {bits.length ? ` · ${bits.join(", ")}…` : ""}
        </span>
      );
    }
    return <span className="results-json-hint">{value.length}</span>;
  }
  if (isPlainObject(value)) {
    const keys = Object.keys(value);
    if (!keys.length) return <span className="results-json-hint">0</span>;
    const featured = PREVIEW_KEYS.filter((key) => key in value).slice(0, 2);
    if (featured.length) {
      const bits = featured.map((key) => {
        const raw = value[key];
        const shown =
          typeof raw === "string"
            ? raw.length > 28
              ? `${raw.slice(0, 28)}…`
              : raw
            : String(raw);
        return `${key}=${shown}`;
      });
      return (
        <span className="results-json-hint">
          {keys.length} · {bits.join(", ")}
          {keys.length > featured.length ? "…" : ""}
        </span>
      );
    }
    const shown = keys.slice(0, 3).join(", ");
    return (
      <span className="results-json-hint">
        {keys.length} · {shown}
        {keys.length > 3 ? "…" : ""}
      </span>
    );
  }
  return null;
}

function childDefaultOpen(child: unknown, depth: number, openLarge: boolean): boolean {
  if (openLarge) return depth + 1 < 2;
  return (
    depth + 1 < 2 &&
    !(Array.isArray(child) && child.length > 12) &&
    !(isPlainObject(child) && Object.keys(child).length > 12)
  );
}

function JsonNode({
  name,
  value,
  path,
  depth,
  defaultOpen,
  openLarge,
}: {
  name: string | null;
  value: unknown;
  path: string;
  depth: number;
  defaultOpen: boolean;
  openLarge: boolean;
}) {
  const { t } = useLocale();
  const [open, setOpen] = useState(defaultOpen);
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const isArray = Array.isArray(value);
  const isObject = isPlainObject(value);
  const expandable = isArray || isObject;
  const pad = 4 + depth * 16;

  if (!expandable) {
    return (
      <div className="results-json-row" style={{ paddingLeft: pad }}>
        <span className="results-json-gutter" aria-hidden="true" />
        {name != null ? <span className="results-json-key">{name}</span> : null}
        {name != null ? <span className="results-json-sep">:</span> : null}
        {formatScalar(value)}
      </div>
    );
  }

  const entries: Array<[string, unknown]> = isArray
    ? value.map((item, index) => [String(index), item])
    : Object.entries(value);
  const shown = entries.slice(0, open ? visibleCount : 0);
  const hidden = Math.max(0, entries.length - visibleCount);

  return (
    <div className="results-json-node">
      <button
        type="button"
        className="results-json-toggle"
        style={{ paddingLeft: pad }}
        aria-expanded={open}
        onClick={() => setOpen((prev) => !prev)}
      >
        <span className="results-json-gutter" aria-hidden="true">
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </span>
        {name != null ? <span className="results-json-key">{name}</span> : null}
        {name != null ? <span className="results-json-sep">:</span> : null}
        <span className="results-json-brace">{isArray ? "[" : "{"}</span>
        {open ? (
          name != null ? (
            <span className="results-json-count">
              {isArray
                ? t("results.jsonArray", { length: entries.length })
                : t("results.jsonObject", { keys: entries.length })}
            </span>
          ) : null
        ) : (
          <>
            <span className="results-json-ellipsis">…</span>
            {collapsedHint(value)}
            <span className="results-json-brace">{isArray ? "]" : "}"}</span>
          </>
        )}
      </button>
      {open ? (
        <div className="results-json-children" data-depth={depth}>
          {shown.map(([key, child]) => (
            <JsonNode
              key={`${path}.${key}`}
              name={key}
              value={child}
              path={`${path}.${key}`}
              depth={depth + 1}
              defaultOpen={childDefaultOpen(child, depth, openLarge)}
              openLarge={openLarge}
            />
          ))}
          {hidden > 0 ? (
            <button
              type="button"
              className="results-json-more"
              style={{ paddingLeft: pad + 20 }}
              onClick={() => setVisibleCount((count) => count + PAGE_SIZE)}
            >
              {t("results.jsonShowMore", { n: Math.min(PAGE_SIZE, hidden), left: hidden })}
            </button>
          ) : null}
          <div className="results-json-close" style={{ paddingLeft: pad }}>
            <span className="results-json-gutter" aria-hidden="true" />
            <span className="results-json-brace">{isArray ? "]" : "}"}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function JsonTreeView({ text, compact = false, defaultOpen = true }: Props) {
  const { t } = useLocale();
  const parsed = useMemo(() => parseJsonPreview(text), [text]);
  const [openLarge, setOpenLarge] = useState(false);

  if (!parsed.ok) {
    return (
      <pre className="results-source">
        <code>{text}</code>
      </pre>
    );
  }

  const summary = summarizeJson(parsed.value);
  let summaryText: ReactNode = null;
  if (summary.kind === "object") {
    summaryText = t("results.jsonObject", { keys: summary.keys });
  } else if (summary.kind === "array") {
    summaryText = t("results.jsonArray", { length: summary.length });
  } else {
    summaryText = t("results.jsonScalar", { type: summary.type });
  }

  const rootIsLargeCollection =
    (Array.isArray(parsed.value) && parsed.value.length > 12) ||
    (isPlainObject(parsed.value) &&
      Object.values(parsed.value).some((child) => Array.isArray(child) && child.length > 12));

  const tree = (
    <div className={compact ? "results-json-tree is-compact" : "results-json-tree"}>
      <JsonNode
        key={openLarge ? "large" : "default"}
        name={null}
        value={parsed.value}
        path="$"
        depth={0}
        defaultOpen={defaultOpen}
        openLarge={openLarge}
      />
    </div>
  );

  if (compact) {
    return <div className="results-json is-compact">{tree}</div>;
  }

  return (
    <div className="results-json">
      <div className="results-json-toolbar">
        <p className="results-json-summary">{summaryText}</p>
        {rootIsLargeCollection ? (
          <button type="button" className="results-json-action" onClick={() => setOpenLarge((prev) => !prev)}>
            {openLarge ? t("results.jsonCollapseLarge") : t("results.jsonExpandLarge")}
          </button>
        ) : null}
      </div>
      {tree}
    </div>
  );
}

const JSONL_PAGE = 40;

export function JsonlTreeView({ text }: { text: string }) {
  const { t } = useLocale();
  const lines = useMemo(
    () => text.split(/\r?\n/).map((line) => line.trimEnd()).filter((line) => line.length > 0),
    [text],
  );
  const [visible, setVisible] = useState(JSONL_PAGE);
  const hidden = Math.max(0, lines.length - visible);

  return (
    <div className="results-jsonl">
      <p className="results-json-summary">{t("results.jsonlLines", { n: lines.length })}</p>
      <div className="results-jsonl-list">
        {lines.slice(0, visible).map((line, index) => (
          <div key={index} className="results-jsonl-item">
            <span className="results-jsonl-index">{index + 1}</span>
            <div className="results-jsonl-body">
              <JsonTreeView text={line} compact defaultOpen={false} />
            </div>
          </div>
        ))}
      </div>
      {hidden > 0 ? (
        <button
          type="button"
          className="results-json-more"
          onClick={() => setVisible((count) => count + JSONL_PAGE)}
        >
          {t("results.jsonShowMore", { n: Math.min(JSONL_PAGE, hidden), left: hidden })}
        </button>
      ) : null}
    </div>
  );
}
