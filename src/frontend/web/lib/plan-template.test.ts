import assert from "node:assert/strict";
import test from "node:test";
import { parsePlanFile, planTemplate } from "./plan-template.ts";
import { activePlan, restorePlan, type Workflow } from "./workspace.ts";

const mapping: Workflow = {
  id: "mapping", target: "mapping", output: "mapping", title: "背景映射", description: "",
  nodes: ["mapping"],
  fields: [
    { id: "database", label: "数据库及版本", required: true, placeholder: "" },
    { id: "geography", label: "地域与时间", required: false, placeholder: "" },
  ],
};

test("template reflects the current workflow and imports filled fields and notes", () => {
  const template = planTemplate(mapping, "new");
  assert.match(template, /## 数据库及版本 \*/);
  assert.match(template, /## 地域与时间/);
  const filled = template
    .replace('<!-- lca-plan-field: "database" -->', '<!-- lca-plan-field: "database" -->\n\necoinvent 3.11')
    .replace("<!-- lca-plan-notes -->", "<!-- lca-plan-notes -->\n\n第一行\n## 补充章节\n第二行");
  assert.deepEqual(parsePlanFile("plan.md", filled, mapping), {
    fields: { database: "ecoinvent 3.11", geography: "" },
    notes: "第一行\n## 补充章节\n第二行",
  });
  assert.match(planTemplate(mapping, "revise"), /本次修改与保留范围/);
});

test("imports structured JSON and rejects invalid or mismatched plans", () => {
  assert.deepEqual(parsePlanFile("plan.json", JSON.stringify({
    workflow: "mapping", fields: { database: "TianGong v2.0.0" },
  }), mapping), { fields: { database: "TianGong v2.0.0" } });
  assert.throws(() => parsePlanFile("plan.md", planTemplate(mapping, "new"), mapping), /没有可导入/);
  assert.throws(() => parsePlanFile("plan.md", planTemplate({ ...mapping, id: "foreground" }, "new"), mapping), /当前任务类型/);
  assert.throws(() => parsePlanFile("plan.json", "{", mapping), /JSON/);
  assert.throws(() => parsePlanFile("plan.json", '{"workflow":"mapping","fields":{"database":3}}', mapping), /文本/);
  assert.throws(() => parsePlanFile("plan.json", '{"workflow":"mapping","fields":{"unknown":"x"}}', mapping), /没有字段/);
  assert.throws(() => parsePlanFile("plan.json", '{"workflow":"mapping","contacts":{"editor":{"reviewer":"override"}}}', mapping), /不支持/);
  assert.throws(() => parsePlanFile("plan.md", "## 未知\n内容", mapping), /无法识别/);
  assert.throws(() => parsePlanFile("plan.pdf", "content", mapping), /不支持/);
});

test("choice values survive import and restore, and old plans remain unrestricted", () => {
  const workflow: Workflow = { ...mapping, fields: [...mapping.fields, {
    id: "process_type", label: "允许的过程类型", required: false, placeholder: "不限",
    options: { UNIT_PROCESS: "单元过程（U）", LCI_RESULT: "系统过程（S）" },
  }] };
  const template = planTemplate(workflow, "new");
  assert.match(template, /UNIT_PROCESS.*LCI_RESULT/);
  const filled = template.replace('<!-- lca-plan-field: "process_type" -->', '$&\n\nUNIT_PROCESS');
  const imported = parsePlanFile("plan.md", filled, workflow);
  const restored = restorePlan(workflow, "new", "", JSON.stringify(imported));
  assert.equal(activePlan(restored, workflow, []).fields.process_type, "UNIT_PROCESS");
  const old = restorePlan(workflow, "new", "", '{"fields":{"database":"U only"}}');
  assert.equal(activePlan(old, workflow, []).fields.process_type, "");
  assert.throws(() => parsePlanFile("plan.json", '{"workflow":"mapping","fields":{"process_type":"other"}}', workflow), /取值无效/);
});
