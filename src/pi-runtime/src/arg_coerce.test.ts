import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createAgentSession, DefaultResourceLoader, ModelRuntime, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import { fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { arr, nullable, obj, str } from "@earendil-works/pi-schema";
import {
  coerceStringifiedArrayArgs,
  dropOptionalEmptyStrings,
  installArgCoerceOnSession,
  schemaAllowsArray,
  tryParseJsonArray,
} from "./arg_coerce.js";
import { compile } from "@earendil-works/pi-schema";

const submitParams = {
  type: "object",
  properties: {
    status: { type: "string" },
    summary: { anyOf: [{ type: "string" }, { type: "null" }] },
    artifacts: {
      anyOf: [{ type: "array", items: { type: "string" } }, { type: "null" }],
    },
  },
};

const writeParams = {
  type: "object",
  properties: {
    path: { type: "string" },
    content: { type: "string" },
  },
};

const reviewerParams = {
  type: "object",
  properties: {
    verdict: { type: "string" },
    issues: {
      anyOf: [
        {
          type: "array",
          items: {
            type: "object",
            properties: {
              where: { type: "string" },
              problem: { type: "string" },
              expected: { type: "string" },
            },
          },
        },
        { type: "null" },
      ],
    },
  },
};

test("schemaAllowsArray detects array and anyOf-array", () => {
  assert.equal(schemaAllowsArray({ type: "array" }), true);
  assert.equal(schemaAllowsArray({ anyOf: [{ type: "array" }, { type: "null" }] }), true);
  assert.equal(schemaAllowsArray({ type: "string" }), false);
  assert.equal(schemaAllowsArray({ anyOf: [{ type: "string" }, { type: "null" }] }), false);
});

test("tryParseJsonArray only accepts JSON arrays", () => {
  assert.deepEqual(tryParseJsonArray('["a","b"]'), ["a", "b"]);
  assert.deepEqual(tryParseJsonArray(["a"]), ["a"]);
  assert.equal(tryParseJsonArray('{"a":1}'), '{"a":1}');
  assert.equal(tryParseJsonArray("not-json"), "not-json");
  assert.equal(tryParseJsonArray('"just-a-string"'), '"just-a-string"');
});

test("coerce stringified artifacts to array; leave already-array; leave bad string", () => {
  const stringified = {
    status: "done",
    summary: "ok",
    artifacts: '[".local/projects/demo/current/foreground.json"]',
  };
  coerceStringifiedArrayArgs(stringified, submitParams);
  assert.deepEqual(stringified.artifacts, [".local/projects/demo/current/foreground.json"]);

  const already = { status: "done", artifacts: ["/a"] };
  coerceStringifiedArrayArgs(already, submitParams);
  assert.deepEqual(already.artifacts, ["/a"]);

  const bad = { status: "done", artifacts: "[not-json" };
  coerceStringifiedArrayArgs(bad, submitParams);
  assert.equal(bad.artifacts, "[not-json");
});

test("write/edit content stays string even if it looks like a JSON array", () => {
  const args = { path: "a.txt", content: '["do-not-parse"]' };
  coerceStringifiedArrayArgs(args, writeParams);
  assert.equal(args.content, '["do-not-parse"]');
});

test("reviewer issues stringified array is coerced", () => {
  const args = {
    verdict: "reject",
    issues: '[{"where":"a","problem":"b","expected":"c"}]',
  };
  coerceStringifiedArrayArgs(args, reviewerParams);
  assert.deepEqual(args.issues, [{ where: "a", problem: "b", expected: "c" }]);
});

test("installArgCoerceOnSession wires prepareArguments before validation shape", () => {
  const def: {
    name: string;
    parameters: typeof submitParams;
    prepareArguments?: (args: unknown) => unknown;
  } = {
    name: "mcp__harness_control__send",
    parameters: submitParams,
  };
  const live: {
    name: string;
    parameters: typeof submitParams;
    prepareArguments?: (args: unknown) => unknown;
  } = {
    name: "mcp__harness_control__send",
    parameters: submitParams,
  };
  const session = {
    getAllTools: () => [{ name: def.name }],
    getToolDefinition: (name: string) => (name === def.name ? def : undefined),
    _toolRegistry: new Map([[live.name, live]]),
  };
  assert.equal(installArgCoerceOnSession(session), 2);
  assert.equal(installArgCoerceOnSession(session), 0); // idempotent

  const raw = {
    status: "done",
    summary: "x",
    artifacts: '["/tmp/claims.json"]',
  };
  const prepared = def.prepareArguments!(raw) as typeof raw;
  assert.deepEqual(prepared.artifacts, ["/tmp/claims.json"]);
  const preparedLive = live.prepareArguments!(structuredClone(raw)) as typeof raw;
  assert.deepEqual(preparedLive.artifacts, ["/tmp/claims.json"]);
});

test("SDK: submit receives parsed artifacts and write preserves JSON-looking text", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "arg-coerce-"));
  t.after(() => rm(dir, { recursive: true, force: true }));

  const provider = fauxProvider();
  const submit = "mcp__harness_control__send";
  provider.setResponses([
    fauxAssistantMessage([
      fauxToolCall(submit, { artifacts: '["/tmp/claims.json"]' }),
      fauxToolCall("write", { path: "note.txt", content: '["x"]' }),
    ], { stopReason: "toolUse" }),
    fauxAssistantMessage("done"),
  ]);

  const modelRuntime = await ModelRuntime.create({
    authPath: path.join(dir, "unused-auth.json"), modelsPath: null,
    modelsStorePath: path.join(dir, "catalog"), allowModelNetwork: false, refreshOnCreate: false,
  });
  modelRuntime.registerNativeProvider(provider.provider);
  const loader = new DefaultResourceLoader({
    cwd: dir, agentDir: dir, noSkills: true, noExtensions: true,
    noContextFiles: true, noPromptTemplates: true, noThemes: true,
  });
  await loader.reload();
  const received: unknown[] = [];
  const { session } = await createAgentSession({
    cwd: dir, agentDir: dir, modelRuntime, model: provider.getModel(), resourceLoader: loader,
    sessionManager: SessionManager.inMemory(dir), settingsManager: SettingsManager.inMemory(),
    tools: [submit, "write"],
    customTools: [{
      name: submit, label: "submit", description: "Record the validated arguments",
      parameters: obj({ artifacts: nullable(arr(str())) }),
      async execute(_id, args) {
        received.push(args);
        return { content: [{ type: "text", text: "ok" }], details: {} };
      },
    }],
  });
  try {
    await session.bindExtensions({});
    installArgCoerceOnSession(session);
    await session.prompt("Submit the artifacts and write the note.");
    assert.deepEqual(received, [{ artifacts: ["/tmp/claims.json"] }]);
    assert.equal(await readFile(path.join(dir, "note.txt"), "utf8"), '["x"]');
  } finally {
    await session.abort();
    session.dispose();
  }
});

test("optional empty strings are dropped; required empty strings stay blocked", () => {
  const schema = {
    type: "object",
    properties: {
      id: { type: "string", pattern: "\\S" },
      note_id: { type: "string", pattern: "\\S" },
      items: {
        type: "array",
        items: {
          type: "object",
          required: ["id"],
          properties: {
            id: { type: "string", pattern: "\\S" },
            calculation_id: { type: "string", pattern: "\\S" },
            reason: { type: "string", pattern: "\\S" },
            correction: {
              type: "object",
              required: ["reason"],
              properties: { reason: { type: "string" } },
            },
          },
        },
      },
    },
    required: ["id"],
  };
  const optional = {
    id: "row",
    note_id: "",
    items: [{ id: "a", calculation_id: "", reason: "", correction: { reason: "" } }],
  };
  dropOptionalEmptyStrings(optional, schema);
  assert.equal("note_id" in optional, false);
  assert.equal("calculation_id" in optional.items[0], false);
  assert.equal("reason" in optional.items[0], false);
  assert.equal(optional.items[0].correction.reason, "");

  const requiredEmpty = { id: "", items: [{ id: "" }] };
  dropOptionalEmptyStrings(requiredEmpty, schema);
  assert.equal(requiredEmpty.id, "");
  assert.equal(requiredEmpty.items[0].id, "");
  assert.equal(compile(schema).validate(requiredEmpty).ok, false);
});

test("schema.inspect path empty string is preserved; unconstrained optional blanks stay", () => {
  const inspect = {
    type: "object",
    properties: {
      path: { type: "string" },
      field: { type: "string", minLength: 1 },
      values: { type: "object" },
    },
  };
  const preview = { path: "", values: { coverage: "partial" } };
  dropOptionalEmptyStrings(preview, inspect);
  assert.equal(preview.path, "");
  assert.deepEqual(preview.values, { coverage: "partial" });

  const blankField = { path: "", field: "" };
  dropOptionalEmptyStrings(blankField, inspect);
  assert.equal(blankField.path, "");
  assert.equal("field" in blankField, false);
});
