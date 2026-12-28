"use client";

import { useEffect, useId, useState } from "react";
import { RefreshCw } from "lucide-react";
import { apiFetch } from "../../lib/api";
import { useText } from "../workspace";

type DatabaseStatus = {
  status: "checking" | "ok" | "busy" | "down";
  database: string;
  message?: string;
};

export function useOpenLcaDatabase(enabled: boolean) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<DatabaseStatus>({ status: "checking", database: "" });

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let timedOut = false;
    const timer = window.setTimeout(() => { timedOut = true; controller.abort(); }, 30000);
    setState({ status: "checking", database: "" });
    async function load() {
      try {
        const options = { cache: "no-store" as const, signal: controller.signal };
        let response = await apiFetch("/api/lca/openlca/status", options);
        let data;
        if (response.status === 404 || response.status === 405) {
          // A backend started before this endpoint was added still exposes diagnostics.
          response = await apiFetch("/api/diagnostics/environment", options);
          if (!response.ok) throw new Error("diagnostics unavailable");
          data = (await response.json())?.openlca;
        } else {
          if (!response.ok) throw new Error("openLCA status unavailable");
          data = await response.json();
        }
        if (controller.signal.aborted) return;
        const connected = data?.ok === true;
        setState({
          status: connected ? "ok" : data?.status === "busy" ? "busy" : "down",
          database: connected && typeof data.database === "string" ? data.database.trim() : "",
          message: typeof data?.message === "string" ? data.message : undefined,
        });
      } catch {
        if (!controller.signal.aborted || timedOut) setState({ status: "down", database: "" });
      } finally {
        window.clearTimeout(timer);
      }
    }
    void load();
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [enabled, attempt]);

  return {
    ...state,
    refresh: () => {
      setState({ status: "checking", database: "" });
      setAttempt(value => value + 1);
    },
  };
}

export function DatabaseField({ field, value, connection, onChange }: {
  field: { id: string; label: string; required: boolean; placeholder: string };
  value: string;
  connection: ReturnType<typeof useOpenLcaDatabase>;
  onChange: (value: string) => void;
}) {
  const t = useText();
  const id = useId();
  const { status, database } = connection;
  const description = status === "checking" ? t("正在连接 openLCA…", "Connecting to openLCA…")
    : status === "ok" ? (database ? t("已连接 openLCA", "openLCA connected") + " · " + database
      : t("已连接 openLCA，未能读取数据库名称，可手动填写。", "openLCA connected; database name unavailable. Enter it manually."))
    : status === "busy" ? t("openLCA 正忙，可刷新或手动填写。", "openLCA is busy. Refresh or enter manually.")
    : t("无法连接 openLCA，可刷新或手动填写。", "Cannot connect to openLCA. Refresh or enter manually.");

  return <div className="lca-field plan-database-field">
    <label htmlFor={id}>{field.label}{field.required ? " *" : ""}</label>
    <input id={id} type="text" placeholder={field.placeholder} required={field.required} value={value}
      onChange={e => onChange(e.target.value)}/>
    <div className="plan-database-status">
      <span role="status" className="plan-database-message" data-status={status}
        title={connection.message ? description + "\n" + connection.message : description}>{description}</span>
      {status === "ok" && database && value !== database &&
        <button type="button" onClick={() => onChange(database)}
          title={t("使用当前 openLCA 数据库：", "Use current openLCA database: ") + database}>
          {t("使用当前数据库", "Use current database")}
        </button>}
      <button type="button" disabled={status === "checking"} onClick={connection.refresh}
        aria-label={t("刷新 openLCA 数据库", "Refresh openLCA database")}
        title={t("刷新 openLCA 数据库", "Refresh openLCA database")}>
        <RefreshCw size={13} aria-hidden="true"/>
      </button>
    </div>
  </div>;
}
