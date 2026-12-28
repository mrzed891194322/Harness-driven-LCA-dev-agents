"use client";

import { useEffect, useRef } from "react";
import { Download, Upload } from "lucide-react";
import { MAX_PLAN_BYTES, parsePlanFile, planTemplate, type ImportedPlan } from "../../lib/plan-template";
import type { Plan, Workflow } from "../../lib/workspace";
import { message, useText } from "../workspace";

export function PlanTemplateActions({ workflow, mode, onImport, onError, onBusy }: {
  workflow: Workflow;
  mode: Plan["mode"];
  onImport: (plan: ImportedPlan) => void;
  onError: (error: string) => void;
  onBusy: (busy: boolean) => void;
}) {
  const t = useText();
  const input = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  function download() {
    onError("");
    try {
      const blob = new Blob([planTemplate(workflow, mode, t)], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `lca-${workflow.id.replace(/[^\w-]/g, "_")}-plan-template.md`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      onError(t("下载模板失败：", "Template download failed: ") + message(error));
    }
  }

  async function upload(file: File) {
    onError("");
    onBusy(true);
    try {
      if (file.size > MAX_PLAN_BYTES)
        throw new Error(t("计划文件不能超过 2 MB。", "The plan file cannot exceed 2 MB."));
      const bytes = await file.arrayBuffer();
      let content: string;
      try { content = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
      catch { throw new Error(t("无法读取计划文件，请使用 UTF-8 编码。", "Cannot read the plan file. Use UTF-8 encoding.")); }
      const imported = parsePlanFile(file.name, content, workflow, t);
      if (mounted.current) onImport(imported);
    } catch (error) {
      if (mounted.current) onError(t("上传计划失败：", "Plan upload failed: ") + message(error));
    } finally {
      onBusy(false);
    }
  }

  return <div className="plan-template-actions">
    <button type="button" onClick={download}><Download size={15} aria-hidden="true"/>{t("下载模板", "Download template")}</button>
    <button type="button" onClick={() => input.current?.click()}><Upload size={15} aria-hidden="true"/>{t("上传计划", "Upload plan")}</button>
    <input ref={input} type="file" hidden accept=".md,.json,text/markdown,application/json"
      aria-label={t("上传计划文件", "Upload plan file")}
      onChange={event => {
        const file = event.target.files?.[0];
        event.target.value = "";
        if (file) void upload(file);
      }}/>
  </div>;
}
