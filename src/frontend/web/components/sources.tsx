"use client";

import { useEffect, useId, useRef, useState } from "react";
import { FileText, MessageSquare, Upload } from "lucide-react";
import { formatSize, type Source } from "../lib/workspace";
import { message, Notice, request, send, useText } from "./workspace";

type Props = {
  path: string; files: Source[]; primaryId?: string; primary?: boolean;
  onUpload: (added: Source[]) => void;
  onPrimary: (id: string) => void;
  onAnnotate: (file: Source) => void;
  onBusy: (busy: boolean) => void;
};

export function Sources({ path, files, primaryId, primary, onUpload, onPrimary, onAnnotate, onBusy }: Props) {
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
    try {
      for (const [index, file] of batch.entries()) {
        setProgress((index + 1) + " / " + batch.length + " · " + file.name);
        const query = new URLSearchParams({ name: file.name, note: "" });
        const source = await request<Source>(path + "/sources?" + query, {
          method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" },
        });
        added.push(source);
      }
    } catch (err) {
      setError(message(err));
    } finally {
      if (added.length) onUpload(added);
      onBusy(false);
      setProgress("");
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
      <p>{t("可混合上传表格、文献、图片和其他文件。需要额外解析工具时，Agent 会说明缺口。", "Mix documents, tables, images or other files. Some formats may require additional readers.")}</p>
      <div className="lca-actions">
        <label className="lca-link">
          <Upload size={15}/>{t("选择文件", "Select files")}
          <input className="lca-hidden" type="file" multiple disabled={!!progress} onChange={e => {
            void upload(Array.from(e.target.files ?? [])); e.target.value = "";
          }} />
        </label>
      </div>
    </div>
    </div>
    <section className="plan-source-pane" aria-label={t("已上传文件", "Uploaded files")}>
      <div className="lca-bar plan-source-head">
        <strong>{t("已上传文件", "Uploaded files")}</strong>
      </div>
      {progress && <span className="plan-source-message" role="status">{progress}</span>}
      <Notice error={error}/>
      {primary && files.length > 0 && <p className="settings-help plan-source-message">{t("指定一份标准 JSON 为主清单，其余文件作为佐证。", "Designate one standard JSON inventory. Other files are evidence.")}</p>}
      <div className="plan-source-scroll">
      <div className="lca-file-list plan-source-list">
        {files.map(file => <div className="lca-file plan-source-card" key={file.id}>
          <div className="plan-source-info">
            <span title={file.name}><strong className="plan-source-name">{file.name}</strong><small>{formatSize(file.size)}</small>{file.note && <small className="plan-source-note" title={file.note}>{file.note}</small>}</span>
          </div>
          <button type="button" className="plan-source-annotate" disabled={!!progress || noteSaving}
            aria-label={(file.note ? t("编辑注释", "Edit annotation") : t("添加注释", "Add annotation")) + "：" + file.name}
            onClick={() => openNote(file)}>
            <MessageSquare size={13} aria-hidden="true"/>
            {file.note ? t("编辑注释", "Edit annotation") : t("添加注释", "Add annotation")}
          </button>
          {primary && <button type="button" disabled={!!progress} aria-pressed={primaryId === file.id}
            onClick={() => onPrimary(file.id)}>
            {primaryId === file.id ? t("主清单", "Primary") : t("设为主清单", "Set primary")}
          </button>}
        </div>)}
      </div>

        {files.length === 0 && <p>{t("还没有参考资料。", "No source files yet.")}</p>}
      </div>
    </section>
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
