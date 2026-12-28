"use client";

import { useRef, useState } from "react";
import { ClipboardPlus, FolderOpen, Upload } from "lucide-react";
import { formatSize, toggleSource, type Source } from "../lib/workspace";
import { message, Notice, request, useText } from "./workspace";

type Props = {
  path: string; files: Source[]; selected: string[]; primary?: boolean;
  onChange: (ids: string[], added: Source[]) => void;
  onBusy: (busy: boolean) => void;
};

export function Sources({ path, files, selected, primary, onChange, onBusy }: Props) {
  const t = useText();
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const folder = useRef<HTMLInputElement>(null);

  async function upload(batch: File[]) {
    if (!batch.length || progress) return;
    onBusy(true);
    setError("");
    const added: Source[] = [];
    try {
      for (const [index, file] of batch.entries()) {
        setProgress((index + 1) + " / " + batch.length + " · " + file.name);
        const relative = file.webkitRelativePath || "";
        const query = new URLSearchParams({ name: file.name, note: [relative, note].filter(Boolean).join("\n") });
        const source = await request<Source>(path + "/sources?" + query, {
          method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" },
        });
        added.push(source);
      }
      setNote("");
      if (batch[0].name.startsWith("paste-")) setText("");
    } catch (err) {
      setError(message(err));
    } finally {
      if (added.length) onChange([...new Set([...selected, ...added.map(source => source.id)])], added);
      onBusy(false);
      setProgress("");
    }
  }

  return <section className="lca-stack">
    <div className="lca-drop" onDragOver={event => event.preventDefault()} onDrop={event => {
      event.preventDefault();
      if (!progress) void upload(Array.from(event.dataTransfer.files));
    }}>
      <strong>{t("拖入一份或多份资料", "Drop one or more files here")}</strong>
      <p>{t("可混合上传表格、文献、图片和其他文件。需要额外解析工具时，Agent 会说明缺口。", "Mix documents, tables, images or other files. Some formats may require additional readers.")}</p>
      <input type="text" value={note} onChange={e => setNote(e.target.value)} disabled={!!progress}
        aria-label={t("来源备注", "Source note")} placeholder={t("可选备注，例如页码、表头、单位或数据用途", "Optional source, units or scope for this upload")} />
      <div className="lca-actions">
        <label className="lca-link">
          <Upload size={15}/>{t("选择文件", "Select files")}
          <input className="lca-hidden" type="file" multiple disabled={!!progress} onChange={e => {
            void upload(Array.from(e.target.files ?? [])); e.target.value = "";
          }} />
        </label>
        <button type="button" disabled={!!progress} onClick={() => {
          folder.current?.setAttribute("webkitdirectory", ""); folder.current?.click();
        }}><FolderOpen size={15}/>{t("选择文件夹", "Select folder")}</button>
        <input hidden ref={folder} type="file" multiple onChange={e => {
          const batch = Array.from(e.target.files ?? []).filter(file => !file.webkitRelativePath.split("/").some(part => part.startsWith(".")));
          void upload(batch); e.target.value = "";
        }} />
      </div>
    </div>
    <details className="lca-detail">
      <summary>{t("直接粘贴文本或表格", "Paste text or tabular data")}</summary>
      <textarea rows={5} disabled={!!progress} value={text} onChange={e => setText(e.target.value)}
        aria-label={t("粘贴资料", "Paste source")} placeholder={t("粘贴后添加为一份独立资料，可多次添加。", "Add each pasted block as a separate source.")} />
      <button type="button" disabled={!!progress || !text.trim()} onClick={() =>
        void upload([new File([text], "paste-" + Date.now() + ".txt", { type: "text/plain" })])}>
        <ClipboardPlus size={16}/>{t("添加并选中", "Add and select")}
      </button>
    </details>
    {progress && <span role="status">{progress}</span>}
    <Notice error={error}/>
    {files.length > 0 && <>
      <div className="lca-bar">
        <strong>{t("已选资料", "Selected sources")} · {selected.length} / {files.length}</strong>
        <button type="button" disabled={!!progress} onClick={() => onChange(selected.length === files.length ? [] : files.map(f => f.id), [])}>
          {selected.length === files.length ? t("取消全选", "Clear selection") : t("全选", "Select all")}
        </button>
      </div>
      {primary && <p className="settings-help">{t("指定一份标准 JSON 为主清单，其余已选文件作为佐证。", "Designate one standard JSON inventory. Other selected files are evidence.")}</p>}
      <div className="lca-file-list">
        {files.map(file => <div className="lca-file" key={file.id}>
          <label><input type="checkbox" disabled={!!progress} checked={selected.includes(file.id)}
            onChange={() => onChange(toggleSource(selected, file.id), [])} />
            <span>{file.name}<small>{file.note || file.id} · {formatSize(file.size)}</small></span>
          </label>
          {primary && selected.includes(file.id) && <button type="button" disabled={!!progress} aria-pressed={selected[0] === file.id}
            onClick={() => onChange([file.id, ...selected.filter(id => id !== file.id)], [])}>
            {selected[0] === file.id ? t("主清单", "Primary") : t("设为主清单", "Set primary")}
          </button>}
        </div>)}
      </div>
    </>}
  </section>;
}
