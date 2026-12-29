import type { Plan, Workflow } from "./workspace.ts";

type Text = (zh: string, en: string) => string;
export const MAX_PLAN_BYTES = 2 * 1024 * 1024;

const chinese: Text = zh => zh;
const singleLine = (value: string) => value.replace(/[\r\n]+/g, " ");

export function planTemplate(workflow: Workflow, mode: Plan["mode"], t: Text = chinese): string {
  const title = `# ${singleLine(workflow.title)} · ${t("计划模板", "Plan template")}`;
  const help = t(
    "> 请在各章节下填写内容，保存为 UTF-8 编码的 .md 文件后上传。带 * 的字段为必填项。",
    "> Fill in the sections below and upload the file as UTF-8 Markdown (.md). Fields marked * are required.",
  );
  const sections = workflow.fields.map(field => {
    const choices = field.options ? " (" + Object.keys(field.options).map(singleLine).join(" / ") + ")" : "";
    return `## ${singleLine(field.label)}${choices}${field.required ? " *" : ""}\n\n<!-- lca-plan-field: ${JSON.stringify(field.id)} -->\n\n`;
  });
  const notes = mode === "revise" ? t("本次修改与保留范围", "Revision goals and scope")
    : t("研究计划与补充要求", "Study plan and instructions");
  sections.push(`## ${notes}\n\n<!-- lca-plan-notes -->\n\n`);
  return `<!-- lca-plan-workflow: ${JSON.stringify(workflow.id)} -->\n${title}\n\n${help}\n\n${sections.join("")}`;
}

export type ImportedPlan = { fields: Record<string, string>; notes?: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parsePlanFile(filename: string, content: string, workflow: Workflow, t: Text = chinese): ImportedPlan {
  const fail = (zh: string, en: string): never => { throw new Error(t(zh, en)); };
  const text = content.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n");
  if (!text.trim()) fail("计划文件为空。", "The plan file is empty.");
  if (/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/.test(text))
    fail("计划文件包含无效字符，请上传 UTF-8 文本文件。", "The plan file contains invalid characters. Upload a UTF-8 text file.");

  const fields = new Map<string, string>();
  let notes: string | undefined;
  const checkWorkflow = (id: unknown) => {
    if (id !== workflow.id)
      fail(`该文件不属于当前任务类型「${workflow.title}」，请下载当前任务类型的模板。`,
        `This file does not belong to the current task type "${workflow.title}". Download the template for the current task type.`);
  };
  const addField = (id: string, value: unknown) => {
    const field = workflow.fields.find(item => item.id === id);
    if (!field) return fail(`当前任务类型没有字段「${id}」。`, `The current task type has no field "${id}".`);
    if (fields.has(id)) fail(`字段「${field.label}」重复。`, `Duplicate field "${field.label}".`);
    if (typeof value !== "string") return fail(`字段「${field.label}」必须是文本。`, `Field "${field.label}" must be text.`);
    const normalized = value.trim().replace(/\n\s*/g, " ");
    if (normalized && field.options && !Object.hasOwn(field.options, normalized))
      fail(`字段「${field.label}」取值无效。`, `Invalid choice for "${field.label}".`);
    fields.set(id, normalized);
  };

  if (/\.json$/i.test(filename)) {
    let data: unknown;
    try { data = JSON.parse(text); }
    catch { return fail("JSON 格式无效，请检查文件内容。", "Invalid JSON. Check the file content."); }
    if (!isRecord(data)) return fail("计划 JSON 必须是对象。", "Plan JSON must be an object.");
    for (const key of Object.keys(data)) {
      if (!["workflow", "fields", "notes"].includes(key))
        fail(`计划文件包含不支持的项目「${key}」。`, `The plan file contains an unsupported item "${key}".`);
    }
    if (!Object.hasOwn(data, "workflow"))
      fail("计划 JSON 缺少 workflow。", "Plan JSON is missing workflow.");
    checkWorkflow(data.workflow);
    if (Object.hasOwn(data, "fields")) {
      if (!isRecord(data.fields)) fail("fields 必须是对象。", "fields must be an object.");
      for (const [id, value] of Object.entries(data.fields as Record<string, unknown>)) addField(id, value);
    }
    if (Object.hasOwn(data, "notes")) {
      if (typeof data.notes !== "string") fail("notes 必须是文本。", "notes must be text.");
      notes = (data.notes as string).trim();
    }
  } else if (/\.md$/i.test(filename)) {
    const lines = text.split("\n");
    const preamble: string[] = [];
    const sections: { heading: string; lines: string[] }[] = [];
    let inNotes = false;

    const identify = (heading: string, body: string[]) => {
      const first = body.findIndex(line => line.trim());
      const marker = first >= 0 ? body[first].trim() : "";
      const fieldMarker = /^<!-- lca-plan-field: (.+) -->$/.exec(marker);
      if (marker === "<!-- lca-plan-notes -->") return { kind: "notes", id: "", marked: first };
      if (fieldMarker) {
        let id: unknown;
        try { id = JSON.parse(fieldMarker[1]); }
        catch { return fail("计划模板中的字段标记无效。", "Invalid field marker in the plan template."); }
        if (typeof id !== "string") return fail("计划模板中的字段标记无效。", "Invalid field marker in the plan template.");
        return { kind: "field", id, marked: first };
      }
      const name = heading.trim();
      const candidates = [name, name.replace(/\s+\*$/, "")];
      if (candidates.some(value => ["研究计划与补充要求", "本次修改与保留范围", "Study plan and instructions", "Revision goals and scope"].includes(value))) {
        const exact = workflow.fields.find(field => singleLine(field.label) === name);
        if (!exact) return { kind: "notes", id: "", marked: -1 };
      }
      const exactMatches = workflow.fields.filter(field => singleLine(field.label) === name);
      const matches = exactMatches.length ? exactMatches : workflow.fields.filter(field =>
        candidates.includes(singleLine(field.label)) || candidates.includes(field.id));
      if (matches.length === 1) return { kind: "field", id: matches[0].id, marked: -1 };
      return fail(`无法识别章节「${name}」，请使用当前任务类型的模板。`,
        `Unrecognized section "${name}". Use the template for the current task type.`);
    };

    for (let index = 0; index < lines.length; index++) {
      const line = lines[index];
      const heading = /^##\s+(.+?)\s*$/.exec(line);
      if (heading && !inNotes) {
        sections.push({ heading: heading[1], lines: [] });
        // The final notes section may itself contain Markdown headings.
        let next = index + 1;
        while (next < lines.length && !lines[next].trim()) next++;
        const marker = lines[next]?.trim() || "";
        const name = heading[1].trim();
        inNotes = marker === "<!-- lca-plan-notes -->" || (
          !marker.startsWith("<!-- lca-plan-field:")
          && ["研究计划与补充要求", "本次修改与保留范围", "Study plan and instructions", "Revision goals and scope"].includes(name)
          && !workflow.fields.some(field => singleLine(field.label) === name)
        );
      } else if (sections.length) sections[sections.length - 1].lines.push(line);
      else preamble.push(line);
    }

    let workflowSeen = false;
    let titleSeen = false;
    for (const raw of preamble) {
      const line = raw.trim();
      if (!line) continue;
      const marker = /^<!-- lca-plan-workflow: (.+) -->$/.exec(line);
      if (marker) {
        if (workflowSeen) fail("计划文件中的任务类型标记重复。", "Duplicate task type marker in the plan file.");
        workflowSeen = true;
        let id: unknown;
        try { id = JSON.parse(marker[1]); }
        catch { return fail("计划文件中的任务类型标记无效。", "Invalid task type marker in the plan file."); }
        checkWorkflow(id);
      } else if (!titleSeen && /^#\s+/.test(line)) {
        titleSeen = true;
      } else if (line === "> 请在各章节下填写内容，保存为 UTF-8 编码的 .md 文件后上传。带 * 的字段为必填项。"
        || line === "> Fill in the sections below and upload the file as UTF-8 Markdown (.md). Fields marked * are required.") {
        continue;
      } else {
        fail("计划文件的章节前存在无法识别的内容，请下载模板并按章节填写。",
          "Unrecognized content before the plan sections. Download the template and fill in its sections.");
      }
    }

    for (const section of sections) {
      const identified = identify(section.heading, section.lines);
      const body = section.lines.filter((_, index) => index !== identified.marked).join("\n").trim();
      if (identified.kind === "notes") {
        if (notes !== undefined) fail("研究计划章节重复。", "Duplicate study plan section.");
        notes = body;
      } else addField(identified.id, body);
    }
  } else {
    fail("不支持此文件格式，请上传 .md 或 .json 计划文件。", "Unsupported file format. Upload a .md or .json plan file.");
  }

  if (![...fields.values()].some(Boolean) && !notes)
    fail("计划文件没有可导入的内容，请先填写模板。", "The plan file has no content to import. Fill in the template first.");
  return { fields: Object.fromEntries(fields), ...(notes !== undefined ? { notes } : {}) };
}
