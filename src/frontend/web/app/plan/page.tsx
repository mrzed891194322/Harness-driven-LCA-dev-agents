"use client";

import { useLocale } from "../../lib/i18n/locale-context";
import { translate } from "../../lib/i18n/messages";
import { uiLang } from "../../lib/run-status";
import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, ClipboardList, Download, FileText, MessageSquare, PenLine, Play, Trash2, Upload, Workflow } from "lucide-react";
import { PreviewBoard } from "../../components/plan/preview-board";
import { WorkflowBoard } from "../../components/plan/workflow-board";
import { apiFetch } from "../../lib/api";
import {
  normalizeReferenceType,
  referenceRowKey,
  REFERENCE_TYPES,
  type ReferenceFile,
  type ReferenceType,
} from "../../lib/reference-types";

type PendingUpload = {
  file: File;
  name: string;
};

type Panel = "fields" | "references" | "workflow" | "preview";

const panels: { id: Panel; labelKey: string }[] = [
  { id: "fields", labelKey: "plan.tab.fill" },
  { id: "references", labelKey: "plan.tab.refs" },
  { id: "workflow", labelKey: "plan.tab.workflow" },
  { id: "preview", labelKey: "plan.tab.preview" },
];

function PanelIcon({ id }: { id: Panel }) {
  const Icon = id === "fields" ? PenLine : id === "references" ? FileText : id === "workflow" ? Workflow : Play;
  return <Icon className="launch-icon" aria-hidden="true" />;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function duplicateReferenceNames(list: PendingUpload[], existing: ReferenceFile[]): string[] {
  const taken = new Set(existing.map((file) => file.name));
  const conflicts: string[] = [];
  for (const item of list) {
    if (taken.has(item.name)) conflicts.push(item.name);
    else taken.add(item.name);
  }
  return [...new Set(conflicts)];
}

function referenceName(file: File): string {
  const relative = file.webkitRelativePath.replaceAll("\\", "/").replace(/^\/+/, "");
  return relative || file.name;
}

function isSkippedReference(name: string): boolean {
  const parts = name.split("/").filter((part) => part && part !== ".");
  return parts.length === 0 || parts.some((part) => part.startsWith(".") || part === "__MACOSX");
}

function pendingFromFile(file: File, name = referenceName(file)): PendingUpload | null {
  const normalized = name.replaceAll("\\", "/").replace(/^\/+/, "");
  if (isSkippedReference(normalized)) return null;
  return { file, name: normalized };
}

function fileFromEntry(entry: FileSystemFileEntry): Promise<File> {
  return new Promise((resolve, reject) => {
    entry.file(resolve, reject);
  });
}

function readEntries(reader: FileSystemDirectoryReader): Promise<FileSystemEntry[]> {
  return new Promise((resolve, reject) => {
    const all: FileSystemEntry[] = [];
    const read = () => {
      reader.readEntries((batch) => {
        if (!batch.length) {
          resolve(all);
          return;
        }
        all.push(...batch);
        read();
      }, reject);
    };
    read();
  });
}

async function pendingFromEntry(entry: FileSystemEntry): Promise<PendingUpload[]> {
  if (entry.name.startsWith(".") || entry.name === "__MACOSX") return [];
  if (entry.isFile) {
    const file = await fileFromEntry(entry as FileSystemFileEntry);
    const item = pendingFromFile(file, entry.fullPath.replace(/^\/+/, ""));
    return item ? [item] : [];
  }
  if (!entry.isDirectory) return [];
  const reader = (entry as FileSystemDirectoryEntry).createReader();
  const children = await readEntries(reader);
  const nested = await Promise.all(children.map((child) => pendingFromEntry(child)));
  return nested.flat();
}

function downloadFilenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const quoted = /filename="([^"]+)"/i.exec(header);
  if (quoted?.[1]) return quoted[1];
  const bare = /filename=([^;]+)/i.exec(header);
  return bare?.[1]?.trim() || fallback;
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const data = (await response.json()) as { detail?: unknown };
    if (typeof data.detail === "string" && data.detail) return data.detail;
  } catch {
    // Response body is not JSON.
  }
  return translate(uiLang(), "plan.reqFail", { status: response.status });
}

export default function PlanPage() {
  const { t } = useLocale();
  const [references, setReferences] = useState<ReferenceFile[]>([]);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [panel, setPanel] = useState<Panel>("fields");
  const [noteTarget, setNoteTarget] = useState<string | null>(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [noteSaving, setNoteSaving] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [planContent, setPlanContent] = useState("");
  const [busy, setBusy] = useState(false);
  const editor = useRef<HTMLTextAreaElement>(null);
  const saveChain = useRef<Promise<void>>(Promise.resolve());
  const saveTimer = useRef<number | undefined>(undefined);
  const planInput = useRef<HTMLInputElement>(null);
  const referenceInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const noteDialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch("/api/plan")
      .then(async response => {
        if (!response.ok) throw new Error(await errorMessage(response));
        return response.json() as Promise<{ references?: ReferenceFile[]; content: string }>;
      })
      .then(data => {
        if (cancelled) return;
        setReferences(data.references ?? []);
        setPlanContent(data.content);
        setLoaded(true);
      })
      .catch(reason => { if (!cancelled) setError(String(reason)); });
    return () => { cancelled = true; };
  }, []);

  function flushDraft() {
    if (saveTimer.current === undefined) return saveChain.current;
    window.clearTimeout(saveTimer.current);
    return saveDraft(planContent);
  }

  function saveDraft(content: string) {
    saveTimer.current = undefined;
    saveChain.current = saveChain.current.then(async () => {
      try {
        const response = await apiFetch("/api/plan", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content }),
        });
        if (!response.ok) throw new Error(await errorMessage(response));
        if (saveTimer.current === undefined) setStatus(t("plan.autoSaved"));
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : t("plan.autoSaveFail"));
      }
    });
    return saveChain.current;
  }

  function editDraft(content: string) {
    setPlanContent(content);
    setStatus("");
    setError("");
    window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => void saveDraft(content), 400);
  }

  useEffect(() => {
    document.documentElement.classList.add("status-fit");
    return () => document.documentElement.classList.remove("status-fit");
  }, []);

  useEffect(() => {
    const dialog = noteDialog.current;
    if (!dialog) return;
    if (noteTarget && !dialog.open) dialog.showModal();
    if (!noteTarget && dialog.open) dialog.close();
    return () => {
      if (dialog.open) dialog.close();
    };
  }, [noteTarget]);

  async function downloadTemplate() {
    setError("");
    try {
      const response = await apiFetch("/api/plan/template");
      if (!response.ok) throw new Error(await errorMessage(response));
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = downloadFilenameFromDisposition(
        response.headers.get("Content-Disposition"),
        "lca-plan.md",
      );
      link.click();
      URL.revokeObjectURL(url);
      // Success: no bottom-bar status line (errors still use setError).
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("plan.templateFail"));
    }
  }

  async function replaceDraft(file?: File) {
    const overwrite = !!planContent.trim();
    if (overwrite && !window.confirm(file ? t("plan.confirmOverwrite", { path: "" }) : t("plan.confirmTemplateSwitch"))) return;
    setBusy(true);
    setError("");
    try {
      await flushDraft();
      if (file) {
        const body = new FormData();
        body.append("file", file);
        const response = await apiFetch("/api/plan/import?overwrite=" + overwrite, { method: "POST", body });
        if (!response.ok) throw new Error(await errorMessage(response));
        const data = (await response.json()) as { content: string };
        setPlanContent(data.content);
        setStatus(t("plan.autoSaved"));
      } else {
        const response = await apiFetch("/api/plan/template");
        if (!response.ok) throw new Error(await errorMessage(response));
        editDraft(await response.text());
      }
      if (editor.current) editor.current.scrollTop = 0;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("plan.readFail"));
    } finally {
      setBusy(false);
    }
  }

  function queueReferences(files: FileList | File[]) {
    const raw = Array.from(files);
    if (!raw.length) return;
    const list = raw
      .map((file) => pendingFromFile(file))
      .filter((item): item is PendingUpload => item !== null);
    void uploadReferences(list);
  }

  async function uploadDropped(entries: FileSystemEntry[]) {
    setUploading(true);
    setError("");
    try {
      const nested = await Promise.all(entries.map((entry) => pendingFromEntry(entry)));
      await uploadReferences(nested.flat(), { alreadyUploading: true });
    } catch (reason) {
      setUploading(false);
      setError(reason instanceof Error ? reason.message : t("plan.refUploadFail"));
    }
  }

  async function uploadReferences(list: PendingUpload[], options?: { alreadyUploading?: boolean }) {
    if (!list.length) {
      setUploading(false);
      setStatus("");
      setError(t("plan.noUpload"));
      return;
    }
    const conflicts = duplicateReferenceNames(list, references);
    if (conflicts.length) {
      setUploading(false);
      setStatus("");
      setError(t("plan.dupUpload", { names: conflicts.map((name) => t("plan.quoteName", { name })).join(t("plan.joinSep")) }));
      return;
    }
    if (!options?.alreadyUploading) setUploading(true);
    setError("");
    const body = new FormData();
    for (const item of list) {
      body.append("files", item.file, item.file.name);
      body.append("paths", item.name);
    }
    try {
      const response = await apiFetch("/api/references", { method: "POST", body });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = (await response.json()) as { files?: ReferenceFile[] };
      setReferences(data.files ?? []);
      setPanel("references");
      setStatus(t("plan.uploadedN", { n: list.length }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("plan.refUploadFail"));
    } finally {
      setUploading(false);
    }
  }

  async function updateReferenceType(file: ReferenceFile, nextType: ReferenceType) {
    const current = normalizeReferenceType(file.type);
    if (current === nextType) return;
    setError("");
    try {
      const query = `?ref_type=${encodeURIComponent(current)}`;
      const response = await apiFetch(`/api/references/${encodeURIComponent(file.name)}/type${query}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type: nextType }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = (await response.json()) as { files?: ReferenceFile[] };
      setReferences(data.files ?? []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("plan.refTypeFail"));
    }
  }

  async function removeReference(file: ReferenceFile) {
    const name = file.name;
    if (!window.confirm(t("plan.confirmRemove", { name }))) return;
    setError("");
    try {
      const query = `?ref_type=${encodeURIComponent(normalizeReferenceType(file.type))}`;
      const response = await apiFetch(`/api/references/${encodeURIComponent(name)}${query}`, { method: "DELETE" });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = (await response.json()) as { files?: ReferenceFile[] };
      setReferences(data.files ?? []);
      setStatus(t("plan.removed", { name }));
      if (noteTarget === name) {
        setNoteTarget(null);
        setNoteDraft("");
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("plan.removeFail"));
    }
  }

  function openNote(file: ReferenceFile) {
    setNoteTarget(file.name);
    setNoteDraft(file.note ?? "");
    setError("");
    setStatus("");
  }

  function closeNote() {
    setNoteTarget(null);
    setNoteDraft("");
  }

  async function saveNote() {
    if (!noteTarget) return;
    setNoteSaving(true);
    setError("");
    try {
      const target = references.find((file) => file.name === noteTarget);
      const query = target ? `?ref_type=${encodeURIComponent(normalizeReferenceType(target.type))}` : "";
      const response = await apiFetch(`/api/references/${encodeURIComponent(noteTarget)}/note${query}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: noteDraft }),
      });
      if (!response.ok) throw new Error(await errorMessage(response));
      const data = (await response.json()) as { files?: ReferenceFile[] };
      setReferences(data.files ?? []);
      setStatus(t("plan.noteSaved"));
      closeNote();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("plan.noteSaveFail"));
    } finally {
      setNoteSaving(false);
    }
  }

  const panelIndex = Math.max(
    0,
    panels.findIndex((item) => item.id === panel),
  );

  function stepPanel(delta: number) {
    const next = panels[panelIndex + delta];
    if (next) setPanel(next.id);
  }

  return (
    <div className="plan-board">
      <section className="settings-card plan-card">
        <div className="section-head plan-head">
          <div className="plan-intro">
            <h2>
              <ClipboardList className="plan-title-icon" size={20} strokeWidth={1.75} aria-hidden="true" />
              {t("plan.title")}
            </h2>
          </div>
        </div>

        <div className="plan-pager">
          <button type="button" onClick={() => stepPanel(-1)} disabled={panelIndex === 0}>
            <ChevronLeft className="launch-icon" aria-hidden="true" />
            {t("plan.prev")}
          </button>
          <div className="plan-tabs" role="tablist" aria-label={t("plan.content")}>
            {panels.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={panel === item.id}
                onClick={() => setPanel(item.id)}
              >
                <PanelIcon id={item.id} />
                {t(item.labelKey)}
                {item.id === "references" && references.length ? (
                  <em>{references.length}</em>
                ) : null}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => stepPanel(1)}
            disabled={panelIndex === panels.length - 1}
          >
            {t("plan.next")}
            <ChevronRight className="launch-icon" aria-hidden="true" />
          </button>
        </div>

        <div className="plan-panel" role="tabpanel">
          <div className="plan-fields" hidden={panel !== "fields"}>
            <div className="plan-study">
              <textarea
                className="study-area plan-document"
                ref={editor}
                value={planContent}
                spellCheck={false}
                aria-label={t("plan.editor")}
                placeholder={t("plan.placeholder")}
                disabled={!loaded || busy}
                onChange={event => editDraft(event.target.value)}
              />
              <aside className="plan-study-side">
                <div className="study-preview">
                  <h3>{t("plan.outline")}</h3>
                  <p>{t("plan.importHint")}</p>
                  <ol className="study-nav">
                    {Array.from(planContent.matchAll(/^#{1,3}[ \t]+(.+)$/gm), match => (
                      <li key={match.index}>
                        <button type="button" onClick={() => {
                          const el = editor.current;
                          if (!el) return;
                          const index = planContent.slice(0, match.index).replace(/\r\n/g, "\n").length;
                          el.setSelectionRange(index, index + match[0].length);
                          el.focus();
                        }}>{match[1]}</button>
                      </li>
                    ))}
                  </ol>
                </div>
              </aside>
            </div>
            <div className="row plan-actions plan-import">
              <button type="button" disabled={!loaded || busy} onClick={() => void replaceDraft()}>
                <PenLine size={16} />{t("plan.useTemplate")}
              </button>
              <span role="status" className="plan-status">{status}</span>
              <div className="plan-import-actions">
                <button type="button" onClick={() => void downloadTemplate()}>
                  <Download className="launch-icon" />{t("plan.downloadTemplate")}
                </button>
                <button type="button" disabled={!loaded || busy} onClick={() => planInput.current?.click()}>
                  <Upload className="launch-icon" />{t("plan.uploadPlan")}
                </button>
                <input ref={planInput} type="file" accept=".md,text/markdown,.yaml,.yml" hidden
                  onChange={event => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (file) void replaceDraft(file);
                  }} />
              </div>
            </div>
          </div>
          {panel === "references" ? (
            <div className="plan-ref">
              <p className="settings-help">
                {t("plan.noteHint")}
              </p>
              <div className="plan-ref-body">
                <div
                  className="plan-drop"
                  data-active={dragOver ? "true" : "false"}
                  onDragOver={(event) => {
                    event.preventDefault();
                    setDragOver(true);
                  }}
                  onDragLeave={() => setDragOver(false)}
                  onDrop={(event) => {
                    event.preventDefault();
                    setDragOver(false);
                    const entries: FileSystemEntry[] = [];
                    for (const item of event.dataTransfer.items) {
                      if (item.kind !== "file") continue;
                      const entry = item.webkitGetAsEntry?.();
                      if (entry) entries.push(entry);
                    }
                    if (entries.length) {
                      void uploadDropped(entries);
                      return;
                    }
                    queueReferences(event.dataTransfer.files);
                  }}
                >
                  <FileText className="launch-icon" aria-hidden="true" />
                  <strong>{uploading ? t("plan.uploading") : t("plan.dropRefs")}</strong>
                  <span>{t("plan.uploadHelp")}</span>
                  <div className="plan-drop-actions">
                    <button type="button" onClick={() => referenceInput.current?.click()} disabled={uploading}>
                      {t("plan.pickFiles")}
                    </button>
                    <button type="button" onClick={() => folderInput.current?.click()} disabled={uploading}>
                      {t("plan.pickFolder")}
                    </button>
                  </div>
                  <input
                    ref={referenceInput}
                    type="file"
                    multiple
                    hidden
                    onChange={(event) => {
                      if (event.target.files?.length) queueReferences(event.target.files);
                    }}
                  />
                  <input
                    ref={folderInput}
                    type="file"
                    multiple
                    hidden
                    // Native directory picker (Chromium, Firefox, Safari).
                    {...{ webkitdirectory: "", directory: "" }}
                    onChange={(event) => {
                      if (event.target.files?.length) queueReferences(event.target.files);
                    }}
                  />
                </div>
                <section className="plan-file-pane" aria-labelledby="uploaded-files-label">
                  <h3 id="uploaded-files-label" className="plan-file-pane-label">{t("plan.uploadedFiles")}</h3>
                  <div className="plan-file-scroll">
                  {references.length ? (
                    <ul className="plan-files">
                      {references.map((file) => (
                        <li
                          key={referenceRowKey(file)}
                          data-active={noteTarget === file.name ? "true" : "false"}
                          data-noted={file.note?.trim() ? "true" : "false"}
                        >
                          <div className="plan-file-actions">
                            <button type="button" onClick={() => openNote(file)}>
                              <MessageSquare className="launch-icon" aria-hidden="true" />
                              {t("plan.note")}
                            </button>
                            <button type="button" onClick={() => void removeReference(file)}>
                              <Trash2 className="launch-icon" aria-hidden="true" />
                              {t("plan.remove")}
                            </button>
                          </div>
                          <strong className="plan-file-name" title={file.name}>
                            {file.name}
                          </strong>
                          <small>{formatSize(file.size)}</small>
                          <div
                            className="plan-file-type-row"
                            onMouseDown={(event) => event.stopPropagation()}
                            onClick={(event) => event.stopPropagation()}
                          >
                            <span className="plan-file-type-prefix">{t("plan.refTypePrefix")}</span>
                            <select
                              className="plan-file-type"
                              value={normalizeReferenceType(file.type)}
                              aria-label={t("plan.refTypeLabel", { name: file.name })}
                              onChange={(event) =>
                                void updateReferenceType(file, event.target.value as ReferenceType)
                              }
                            >
                              {REFERENCE_TYPES.map((kind) => (
                                <option key={kind} value={kind}>
                                  {t(`plan.refType.${kind}`)}
                                </option>
                              ))}
                            </select>
                          </div>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="settings-meta">{t("plan.noRefs")}</p>
                  )}
                  </div>
                </section>
              </div>
            </div>
          ) : panel === "workflow" ? (
            <WorkflowBoard />
          ) : panel === "preview" ? (
            <PreviewBoard plan={planContent} references={references} busy={!loaded || busy || uploading}
              beforeStart={flushDraft} />
          ) : null}
        </div>

        {panel !== "fields" && status ? <p className="plan-status">{status}</p> : null}
        {error && !noteTarget ? <p className="status-banner error">{error}</p> : null}
      </section>
      <dialog
        ref={noteDialog}
        className="plan-note-dialog"
        aria-labelledby="plan-note-title"
        onClose={closeNote}
        onClick={(event) => {
          if (event.target === noteDialog.current) closeNote();
        }}
      >
        <form
          className="plan-note"
          onSubmit={(event) => {
            event.preventDefault();
            void saveNote();
          }}
        >
          <h2 id="plan-note-title">{t("plan.noteTitle", { name: noteTarget ?? "" })}</h2>
          <textarea
            id="plan-note"
            value={noteDraft}
            placeholder={t("plan.noteHelp")}
            onChange={(event) => setNoteDraft(event.target.value)}
          />
          {error ? <p className="status-banner error">{error}</p> : null}
          <div className="plan-note-actions">
            <button type="button" onClick={closeNote}>
              {t("common.close")}
            </button>
            <button type="submit" className="primary" disabled={noteSaving}>
              {noteSaving ? t("common.saving") : t("common.save")}
            </button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
