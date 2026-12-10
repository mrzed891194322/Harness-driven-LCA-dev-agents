"use client";

import { useLocale } from "../../lib/i18n/locale-context";
import { useEffect, useRef, useState } from "react";
import { Eraser } from "lucide-react";
import { apiFetch } from "../../lib/api";
import {
  emptyPlanFields,
  ensureOpenlcaItems,
  filterValidItems,
  isSpecialItem,
  itemContent,
  itemTitle,
  normalizePlanFields,
  type PlanFields,
  type PlanItem,
  SPECIAL_TITLES,
} from "./plan-fields";

export type { PlanFields };
export type PlanTemplateSection = { id: string; required?: boolean };

const LCIA_METHODS = [
  "ReCiPe 2016 Midpoint (H)",
  "ReCiPe 2016 Endpoint (H)",
  "EF 3.1",
  "CML-IA baseline",
  "IPCC 2021",
  "TRACI 2.1",
];

export type WorkRow = {
  id: string;
  label: string;
  value: string;
  required: boolean;
  gaps: string[];
};

export type StudyWork = {
  rows: WorkRow[];
  plan: PlanFields;
};

/** Form / nav blocks: text items + one openLCA host (database); lcia is nested. */
function studyBlocks(items: PlanItem[]): { item: PlanItem; index: number }[] {
  return items
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => !(isSpecialItem(item) && item.type === "lcia"));
}

function buildWork(plan: PlanFields, databaseLabel: string, useDbLabel: string, unusedLabel: string): StudyWork {
  const legalPlan: PlanFields = { ...plan, items: ensureOpenlcaItems(filterValidItems(plan.items)) };
  const rows: WorkRow[] = [];
  let order = 0;
  legalPlan.items.forEach((item, index) => {
    if (isSpecialItem(item) && item.type === "lcia") return;
    if (isSpecialItem(item) && item.type === "database") {
      order += 1;
      const lcia = legalPlan.items.find((entry) => isSpecialItem(entry) && entry.type === "lcia");
      if (!item.enable) {
        rows.push({
          id: `item-${index}`,
          label: `${order} ${useDbLabel}`,
          value: unusedLabel,
          required: false,
          gaps: [],
        });
        return;
      }
      const manual = itemContent(item).trim();
      rows.push({
        id: `item-${index}`,
        label: `${order} ${itemTitle(item)}`,
        value: manual || databaseLabel,
        required: false,
        gaps: [],
      });
      if (lcia && isSpecialItem(lcia)) {
        order += 1;
        const lciaIndex = legalPlan.items.indexOf(lcia);
        const value = itemContent(lcia);
        rows.push({
          id: `item-${lciaIndex}`,
          label: `${order} ${itemTitle(lcia)}`,
          value,
          required: true,
          gaps: value.trim() ? [] : [itemTitle(lcia)],
        });
      }
      return;
    }
    order += 1;
    const value = itemContent(item);
    const empty = !value.trim();
    const title = itemTitle(item);
    const optional = title.includes("特殊") || title.includes("环境影响");
    rows.push({
      id: `item-${index}`,
      label: `${order} ${title}`,
      value,
      required: !optional,
      gaps: empty && !optional ? [title] : [],
    });
  });
  return { rows, plan: legalPlan };
}

export function emptyStudyWork(): StudyWork {
  return buildWork(emptyPlanFields(), "", "是否使用LCA数据库", "未使用");
}

function scrollContainer(main: HTMLElement) {
  if (main.scrollHeight > main.clientHeight + 1) return main;
  const parent = main.parentElement;
  if (parent && parent.scrollHeight > parent.clientHeight + 1) return parent;
  return main;
}

export function StudyForm({
  source,
  sourceKey,
  onWork,
  templateId,
}: {
  source: PlanFields;
  sourceKey: number;
  onWork?: (work: StudyWork) => void;
  /** Kept for parent wiring; openLCA block is template-independent. */
  templateId?: string;
  templateSections?: PlanTemplateSection[];
}) {
  const { t } = useLocale();
  const sourceRef = useRef(source);
  sourceRef.current = source;
  const mainRef = useRef<HTMLDivElement>(null);
  const [plan, setPlan] = useState<PlanFields>(() => normalizePlanFields(source));
  const [openlcaOk, setOpenlcaOk] = useState<boolean | null>(null);
  const [databaseName, setDatabaseName] = useState("");
  const [checking, setChecking] = useState(false);
  const [activeId, setActiveId] = useState("item-0");
  const onWorkRef = useRef(onWork);
  onWorkRef.current = onWork;
  const lastWorkJson = useRef("");

  useEffect(() => {
    setPlan(normalizePlanFields(sourceRef.current, templateId));
  }, [sourceKey]);

  useEffect(() => {
    if (!templateId) return;
    setPlan((prev) => (prev.template_id === templateId ? prev : { ...prev, template_id: templateId }));
  }, [templateId]);

  useEffect(() => {
    void refreshOpenLca();
  }, []);

  const shown = studyBlocks(plan.items);

  useEffect(() => {
    const root = mainRef.current;
    if (!root) return;
    const update = () => {
      const scroller = scrollContainer(root);
      const origin = scroller.getBoundingClientRect().top;
      let current = shown[0] ? `item-${shown[0].index}` : "item-0";
      for (const { index } of shown) {
        const element = document.getElementById(`item-${index}`);
        if (element && element.getBoundingClientRect().top - origin <= 48) current = `item-${index}`;
      }
      setActiveId(current);
    };
    update();
    const scroller = scrollContainer(root);
    scroller.addEventListener("scroll", update, { passive: true });
    return () => scroller.removeEventListener("scroll", update);
  }, [shown]);

  async function refreshOpenLca() {
    setChecking(true);
    try {
      const response = await apiFetch("/api/diagnostics/environment");
      const data = (await response.json()) as { openlca?: { ok?: boolean; database?: string } };
      const connected = Boolean(response.ok && data.openlca?.ok);
      setOpenlcaOk(connected);
      setDatabaseName(connected && typeof data.openlca?.database === "string" ? data.openlca.database : "");
    } catch {
      setOpenlcaOk(false);
      setDatabaseName("");
    } finally {
      setChecking(false);
    }
  }

  function patchItem(index: number, partial: Partial<PlanItem>) {
    setPlan((prev) => {
      const items = prev.items.map((item, i) => {
        if (i !== index) return item;
        if (isSpecialItem(item)) {
          return { ...item, ...partial, type: item.type } as PlanItem;
        }
        return { ...item, ...partial, title: (partial as PlanTextPatch).title ?? item.title } as PlanItem;
      });
      return { ...prev, items: ensureOpenlcaItems(items) };
    });
  }

  type PlanTextPatch = { title?: string; content?: string };

  function setOpenlcaEnabled(next: boolean) {
    setPlan((prev) => ({
      ...prev,
      items: ensureOpenlcaItems(
        prev.items.map((item) => (isSpecialItem(item) ? { ...item, enable: next } : item)),
      ),
    }));
  }

  function clearPlan() {
    setPlan((prev) => ({
      ...prev,
      items: ensureOpenlcaItems(
        prev.items.map((item) => {
          if (isSpecialItem(item)) {
            return { ...item, content: "" };
          }
          return { ...item, content: "" };
        }),
      ),
    }));
  }

  function jumpTo(id: string) {
    const root = mainRef.current;
    const target = document.getElementById(id);
    if (!root || !target) return;
    setActiveId(id);
    const scroller = scrollContainer(root);
    const top = scroller.scrollTop + target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 8;
    scroller.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
  }

  const databaseLabel =
    databaseName ||
    (openlcaOk ? t("study.dbConnectedNoName") : openlcaOk === false ? t("study.disconnected") : t("study.reading"));

  useEffect(() => {
    const nextPlan = { ...plan, template_id: templateId || plan.template_id, items: ensureOpenlcaItems(plan.items) };
    const work = buildWork(nextPlan, databaseLabel, t("study.useDb"), t("study.dbUnused"));
    const json = JSON.stringify(work);
    if (json === lastWorkJson.current) return;
    lastWorkJson.current = json;
    onWorkRef.current?.(work);
  }, [plan, databaseLabel, templateId, t]);

  return (
    <div className="plan-study">
      <div className="plan-study-main" ref={mainRef}>
        {shown.map(({ item, index }, order) => {
          const id = `item-${index}`;
          const title = itemTitle(item);
          if (isSpecialItem(item) && item.type === "database") {
            const lciaIndex = plan.items.findIndex((entry) => isSpecialItem(entry) && entry.type === "lcia");
            const lciaItem = lciaIndex >= 0 ? plan.items[lciaIndex] : null;
            return (
              <section className="study-block" id={id} key={id}>
                <div className="study-block-head">
                  <h3>
                    <span className="study-num">{order + 1}</span>
                    <label className="study-toggle study-toggle-title">
                      <input
                        type="checkbox"
                        checked={item.enable}
                        aria-controls={item.enable ? `${id}-openlca-panel` : undefined}
                        aria-expanded={item.enable}
                        onChange={(event) => setOpenlcaEnabled(event.target.checked)}
                      />
                      <span>{t("study.useDb")}</span>
                    </label>
                    <em>{t("study.useDbHint")}</em>
                  </h3>
                </div>
                {item.enable ? (
                  <div className="study-openlca-panel" id={`${id}-openlca-panel`} role="region" aria-label={t("study.openlcaOptions")}>
                    <div className="study-openlca-field">
                      <div className="study-block-head">
                        <h4>{SPECIAL_TITLES.database}</h4>
                        <span className={`study-link${openlcaOk ? " on" : ""}`}>
                          {checking ? t("study.checking") : openlcaOk ? t("study.olcaOk") : t("study.olcaDown")}
                          <button type="button" onClick={() => void refreshOpenLca()} disabled={checking}>
                            {t("study.refresh")}
                          </button>
                        </span>
                      </div>
                      <p>{t("study.dbChangeHint")}</p>
                      {databaseName ? (
                        <input
                          className="study-locked"
                          type="text"
                          readOnly
                          aria-readonly="true"
                          aria-label={t("study.dbConnectedName")}
                          value={databaseName}
                        />
                      ) : null}
                    </div>
                    <div className="study-openlca-field">
                      <h4>{SPECIAL_TITLES.lcia}</h4>
                      <p>{t("study.lciaHelp")}</p>
                      <select
                        aria-label={t("study.method")}
                        value={lciaItem && isSpecialItem(lciaItem) ? lciaItem.content || "" : ""}
                        onChange={(event) => {
                          if (lciaIndex < 0) return;
                          patchItem(lciaIndex, { content: event.target.value, enable: true });
                        }}
                      >
                        <option value="">{t("study.pickMethod")}</option>
                        {LCIA_METHODS.map((method) => (
                          <option key={method} value={method}>
                            {method}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="study-openlca-field">
                      <h4>{t("study.dbManual")}</h4>
                      <p>{t("study.dbManualHelp")}</p>
                      <input
                        className="study-area study-line"
                        type="text"
                        aria-label={t("study.dbManual")}
                        placeholder={t("study.dbManualPh")}
                        value={item.content || ""}
                        onChange={(event) => patchItem(index, { content: event.target.value, enable: true })}
                      />
                    </div>
                  </div>
                ) : null}
              </section>
            );
          }
          return (
            <section className="study-block" id={id} key={id}>
              <h3>
                <span className="study-num">{order + 1}</span>
                {title}
              </h3>
              <input
                className="study-area study-line"
                type="text"
                value={itemContent(item)}
                aria-label={title}
                onChange={(event) => patchItem(index, { content: event.target.value })}
              />
            </section>
          );
        })}
      </div>

      <aside className="plan-study-side">
        <nav className="study-preview" aria-label={t("study.settings")}>
          <div className="study-preview-head">
            <h3>{t("study.previewTitle")}</h3>
            <button type="button" className="study-clear" onClick={clearPlan}>
              <Eraser size={14} aria-hidden="true" />
              {t("study.clear")}
            </button>
          </div>
          <p>{t("study.previewHelp")}</p>
          <ol className="study-nav">
            {shown.map(({ item, index }, order) => {
              const id = `item-${index}`;
              let summary = itemContent(item);
              let label = itemTitle(item);
              if (isSpecialItem(item) && item.type === "database") {
                label = t("study.useDb");
                if (!item.enable) {
                  summary = t("study.dbUnused");
                } else {
                  const lcia = plan.items.find((entry) => isSpecialItem(entry) && entry.type === "lcia");
                  const method = lcia && isSpecialItem(lcia) ? itemContent(lcia) : "";
                  const manual = itemContent(item).trim();
                  summary = [manual || databaseLabel, method].filter(Boolean).join(" · ");
                }
              }
              return (
                <li key={id}>
                  <button
                    type="button"
                    aria-current={activeId === id ? "true" : undefined}
                    title={summary || undefined}
                    onClick={() => jumpTo(id)}
                  >
                    <strong>
                      <span className="study-num">{order + 1}</span>
                      {label}
                    </strong>
                    <span className={summary ? undefined : "is-empty"}>{summary || t("study.unfilled")}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </nav>
      </aside>
    </div>
  );
}
