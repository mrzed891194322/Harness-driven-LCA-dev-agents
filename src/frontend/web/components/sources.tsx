"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ClipboardPaste, FileText, MessageSquare, Upload } from "lucide-react";
import { formatSize, type Source } from "../lib/workspace";
import { message, Notice, request, send, useText } from "./workspace";

type Props = {
  path: string; files: Source[]; primaryId?: string; standard: boolean; selectedIds: string[];
  onUpload: (added: Source[], path: string) => void;
  /** Resolve the upload target first, e.g. a fresh hidden panel project. */
  preparePath?: () => Promise<string>;
  onSelect: (ids: string[]) => void;
  onAnnotate: (file: Source) => void;
  onBusy: (busy: boolean) => void;
};

export function Sources({ path, files, primaryId, standard, selectedIds, onUpload, onSelect, onAnnotate, onBusy, preparePath }: Props) {
  const t = useText();
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const [noteTarget, setNoteTarget] = useState<Source | null>(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [noteError, setNoteError] = useState("");
  const [noteSaving, setNoteSaving] = useState(false);
  const noteDialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const pasteDialog = useRef<HTMLDialogElement>(null);
  const pasteTitle = useId();
  const [paste, setPaste] = useState("");
  const selected = new Set(selectedIds);

  useEffect(() => {
    const dialog = noteDialog.current;
    if (!dialog) return;
    if (noteTarget && !dialog.open) dialog.showModal();
    if (!noteTarget && dialog.open) dialog.close();
  }, [noteTarget]);

  async function upload(batch: File[]) {
    if (!batch.length || progress) return;
    onBusy(true);
    setError("");
    const added: Source[] = [];
    let target = path;
    try {
      if (preparePath) target = await preparePath();
      for (const [index, file] of batch.entries()) {
        setProgress((index + 1) + " / " + batch.length + " · " + file.name);
        const query = new URLSearchParams({ name: file.name, note: "" });
        const source = await request<Source>(target + "/sources?" + query, {
          method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" },
        });
        added.push(source);
      }
      return true;
    } catch (err) {
      setError(message(err));
      return false;
    } finally {
      if (added.length) onUpload(added, target);
      onBusy(false);
      setProgress("");
    }
  }

  async function addPaste() {
    if (!paste.trim() || progress) return;
    const file = new File([paste], t("粘贴文本", "Pasted text") + "-" + Date.now() + ".txt", { type: "text/plain" });
    if (await upload([file])) {
      setPaste("");
      pasteDialog.current?.close();
    }
  }

  function openNote(file: Source) {
    setNoteTarget(file);
    setNoteDraft(file.note ?? "");
    setNoteError("");
  }

  function closeNote() {
    if (noteSaving) return;
    setNoteTarget(null);
    setNoteDraft("");
    setNoteError("");
  }

  async function saveNote(note: string) {
    if (!noteTarget || noteSaving) return;
    setNoteSaving(true);
    onBusy(true);
    setNoteError("");
    try {
      const saved = await send<Source>(
        path + "/sources/" + encodeURIComponent(noteTarget.id) + "/note",
        { note },
        "PUT",
      );
      onAnnotate(saved);
      setNoteTarget(null);
      setNoteDraft("");
    } catch (err) {
      setNoteError(t("注释保存失败：", "Could not save annotation: ") + message(err));
    } finally {
      setNoteSaving(false);
      onBusy(false);
    }
  }

  return <section className="plan-sources">
    <div className="plan-source-upload">
    <div className="lca-drop plan-source-drop" data-active={dragOver ? "true" : "false"}
      onDragOver={event => { event.preventDefault(); setDragOver(true); }}
      onDragLeave={() => setDragOver(false)} onDrop={event => {
      event.preventDefault();
      setDragOver(false);
      if (!progress) void upload(Array.from(event.dataTransfer.files));
    }}>
      <FileText size={28} strokeWidth={1.5} aria-hidden="true"/>
      <strong>{t("拖入一份或多份资料", "Drop one or more files here")}</strong>
      <p>{t("可上传 Excel、PDF、Word 和文本等资料。粘贴的片段将保存为独立的文本文件。", "Add spreadsheets, PDFs, Word documents or text. Pasted text is saved as a separate file.")}</p>
      <div className="lca-actions">
        <label className="lca-link">
          <Upload size={15}/>{t("选择文件", "Select files")}
          <input className="lca-hidden" type="file" multiple disabled={!!progress} onChange={e => {
            void upload(Array.from(e.target.files ?? [])); e.target.value = "";
          }} />
        </label>
        <button type="button" onClick={() => { setError(""); pasteDialog.current?.showModal(); }}>
          <ClipboardPaste size={15}/>{t("粘贴文本", "Paste text")}
        </button>
      </div>
    </div>
    </div>
    <section className="plan-source-pane" aria-label={t("已上传文件", "Uploaded files")}>
      <div className="lca-bar plan-source-head">
        <strong>{t("本次选用", "Selected")} · {selected.size} / {files.length}</strong>
        {files.length > 0 && <div className="lca-actions">
          <button type="button" onClick={() => onSelect(files.map(file => file.id))}>{t("全选", "Select all")}</button>
          <button type="button" onClick={() => onSelect(primaryId ? [primaryId] : [])}>
            {primaryId ? t("仅保留主清单", "Primary only") : t("全部取消", "Deselect all")}
          </button>
        </div>}
      </div>
      {progress && <span className="plan-source-message" role="status">{progress}</span>}
      <Notice error={error}/>
      {standard && <p className="settings-help plan-source-message">{t("请在上方选择主清单。其他资料可按需勾选。", "Choose a primary inventory above. Additional files are optional.")}</p>}
      <div className="plan-source-scroll">
      <div className="lca-file-list plan-source-list">
        {files.map(file => <div className="lca-file plan-source-card" key={file.id}>
          <label className="plan-source-check">
            <input type="checkbox" checked={selected.has(file.id)} disabled={primaryId === file.id}
              aria-label={t("本次选用 ", "Include ") + file.name + " " + file.id}
              onChange={event => onSelect(event.target.checked ? [...selectedIds, file.id] : selectedIds.filter(id => id !== file.id))}/>
            <small title={file.id}>{primaryId === file.id ? t("主清单", "Primary") : file.id.slice(-8)}</small>
          </label>
          <div className="plan-source-info">
            <span title={file.name}><strong className="plan-source-name">{file.name}</strong><small>{formatSize(file.size)}</small>{file.note && <small className="plan-source-note" title={file.note}>{file.note}</small>}</span>
          </div>
          <button type="button" className="plan-source-annotate" disabled={!!progress || noteSaving}
            aria-label={(file.note ? t("编辑注释", "Edit annotation") : t("添加注释", "Add annotation")) + "：" + file.name}
            onClick={() => openNote(file)}>
            <MessageSquare size={13} aria-hidden="true"/>
            {file.note ? t("编辑注释", "Edit annotation") : t("添加注释", "Add annotation")}
          </button>
        </div>)}
      </div>

        {files.length === 0 && <p>{t("还没有参考资料。", "No source files yet.")}</p>}
      </div>
    </section>
    <dialog ref={pasteDialog} className="plan-note-dialog" aria-labelledby={pasteTitle}
      onCancel={event => { if (progress) event.preventDefault(); }}>
      <form className="plan-note" onSubmit={event => { event.preventDefault(); void addPaste(); }}>
        <h2 id={pasteTitle}>{t("粘贴文本", "Paste text")}</h2>
        <textarea rows={8} autoFocus aria-label={t("资料原文", "Source text")} value={paste}
          placeholder={t("粘贴表格、原文片段或数据。", "Paste a table, an excerpt or data.")}
          onChange={event => setPaste(event.target.value)}/>
        <Notice error={error}/>
        <div className="plan-note-actions">
          <button type="button" disabled={!!progress} onClick={() => pasteDialog.current?.close()}>{t("取消", "Cancel")}</button>
          <button type="submit" className="primary" disabled={!!progress || !paste.trim()}>{t("添加为资料", "Add as source")}</button>
        </div>
      </form>
    </dialog>
    <dialog ref={noteDialog} className="plan-note-dialog" aria-labelledby={titleId}
      onCancel={event => { event.preventDefault(); closeNote(); }}
      onClick={event => { if (event.target === noteDialog.current) closeNote(); }}>
      <form className="plan-note" onSubmit={event => { event.preventDefault(); void saveNote(noteDraft); }}>
        <h2 id={titleId}>{t("对「", "Annotation for 「") + (noteTarget?.name ?? "") + t("」的注释", "」")}</h2>
        <textarea rows={6} autoFocus value={noteDraft} disabled={noteSaving}
          aria-label={t("文件注释", "File annotation")}
          placeholder={t("注释会作为对 Agent 的提示，让你可以指定 Agent 如何处理这份文件。", "Describe how the Agent should use this file.")}
          onChange={event => setNoteDraft(event.target.value)}/>
        <Notice error={noteError}/>
        <div className="plan-note-actions">
          {noteTarget?.note && <button type="button" className="plan-note-clear" disabled={noteSaving}
            onClick={() => void saveNote("")}>{t("清除注释", "Clear annotation")}</button>}
          <button type="button" disabled={noteSaving} onClick={closeNote}>{t("取消", "Cancel")}</button>
          <button type="submit" className="primary" disabled={noteSaving}>
            {noteSaving ? t("正在保存…", "Saving…") : t("保存", "Save")}
          </button>
        </div>
      </form>
    </dialog>
  </section>;
}
