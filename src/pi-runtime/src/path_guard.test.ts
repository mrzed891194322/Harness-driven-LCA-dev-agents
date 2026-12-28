import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { channel } from "node:diagnostics_channel";
import type { ChildProcess } from "node:child_process";
import { PathGuard, type GuardRecord } from "./path_guard.js";

function setup() {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "pguard-")));
  fs.mkdirSync(path.join(root, "workspace", "runs"), { recursive: true });
  fs.mkdirSync(path.join(root, "harness", "knowledge"), { recursive: true });
  fs.mkdirSync(path.join(root, "harness", "prompts"), { recursive: true });
  fs.mkdirSync(path.join(root, "docs"), { recursive: true });
  fs.writeFileSync(path.join(root, "workspace", "a.txt"), "a");
  fs.writeFileSync(path.join(root, "harness", "knowledge", "k.md"), "k");
  fs.mkdirSync(path.join(root, "docs", "ops"), { recursive: true });
  fs.writeFileSync(path.join(root, "docs", "ops", "ISSUES.md"), "secret");
  fs.symlinkSync(path.join(root, "docs"), path.join(root, "workspace", "escape"));
  const records: GuardRecord[] = [];
  const logFile = path.join(root, ".local", "guard.jsonl");
  const guard = new PathGuard({
    sessionKey: "s",
    cwd: root,
    readGlobs: [`${root}/workspace/**`, `${root}/harness/knowledge/**`],
    writeGlobs: [`${root}/workspace/**`],
    logFile,
    notify: (r) => records.push(r),
  });
  return { root, guard, records, logFile };
}

test("read inside workspace is allowed", () => {
  const { guard } = setup();
  assert.equal(guard.onToolCall("read", { path: "workspace/a.txt" }), undefined);
  assert.equal(guard.onToolCall("write", { path: "workspace/runs/new/out.json" }), undefined);
});

test("read under harness/knowledge is allowed", () => {
  const { guard } = setup();
  assert.equal(guard.onToolCall("read", { path: "harness/knowledge/k.md" }), undefined);
  assert.equal(guard.onToolCall("grep", { pattern: "x", path: "harness/knowledge" }), undefined);
});

test("docs/ and other harness content are denied and logged", () => {
  const { guard, records, logFile, root } = setup();
  const res = guard.onToolCall("read", { path: "docs/ops/ISSUES.md" });
  assert.equal(res?.block, true);
  assert.match(res!.reason, /权限拒绝/);
  assert.equal(guard.onToolCall("ls", { path: "harness/prompts" })?.block, true);
  assert.equal(records[0].action, "denied");
  assert.equal(records[0].resolved_path, path.join(root, "docs", "ops", "ISSUES.md"));
  assert.ok(fs.readFileSync(logFile, "utf8").includes("docs/ops/ISSUES.md"));
});

test("../ escape is denied", () => {
  const { guard } = setup();
  assert.equal(guard.onToolCall("read", { path: "workspace/../docs/ops/ISSUES.md" })?.block, true);
  assert.equal(guard.onToolCall("find", { pattern: "*", path: "workspace/.." })?.block, true);
});

test("symlink escape is denied", () => {
  const { guard } = setup();
  assert.equal(guard.onToolCall("read", { path: "workspace/escape/ISSUES.md" })?.block, true);
  assert.equal(guard.onToolCall("write", { path: "workspace/escape/new.md" })?.block, true);
});

test("write outside workspace is denied (even in readable knowledge)", () => {
  const { guard } = setup();
  assert.equal(guard.onToolCall("write", { path: "harness/knowledge/k.md" })?.block, true);
  assert.equal(guard.onToolCall("edit", { path: "/tmp/x.txt", edits: [] })?.block, true);
});

test("grep/find/ls without path are pointed at the workspace", () => {
  const { guard, root } = setup();
  const input: Record<string, unknown> = { pattern: "x" };
  assert.equal(guard.onToolCall("grep", input), undefined);
  assert.equal(input.path, path.join(root, "workspace"));
});

test("pathless searches browse artifacts, skip denied roots and fall back to writable roots", () => {
  const { root } = setup();
  const artifacts = path.join(root, "workspace/artifacts");
  const denied = path.join(artifacts, "_results");
  const notes = path.join(root, "workspace/runs/n/notes");
  for (const readGlobs of [[artifacts], [denied, artifacts], [denied]]) {
    const guard = new PathGuard({
      sessionKey: "s", cwd: root, readGlobs, writeGlobs: [`${notes}/**`],
      deniedReadGlobs: [path.join(artifacts, "_results/**")],
    });
    assert.equal(guard.onToolCall("read", { path: artifacts })?.block, true);
    for (const tool of ["grep", "ls", "find"]) {
      const input: Record<string, unknown> = tool === "ls" ? {} : { pattern: "x" };
      assert.equal(guard.onToolCall(tool, input), undefined);
      assert.equal(input.path, readGlobs.includes(artifacts) ? artifacts : notes);
      assert.equal(guard.onToolCall(tool, { path: denied })?.block, true);
    }
  }
});

test("bash is logged, not blocked; out-of-scope paths flagged", () => {
  const { guard, records } = setup();
  assert.equal(guard.onToolCall("bash", { command: "cat docs/ops/ISSUES.md && ls workspace/" }), undefined);
  const rec = records.at(-1)!;
  assert.equal(rec.action, "bash_command");
  assert.deepEqual(rec.out_of_scope?.map((f) => f.requested), ["docs/ops/ISSUES.md"]);
});

test("empty scopes deny everything (fail closed)", () => {
  const g = new PathGuard({ sessionKey: "s", cwd: "/tmp", readGlobs: [], writeGlobs: [] });
  assert.equal(g.onToolCall("read", { path: "/etc/hostname" })?.block, true);
  assert.equal(g.onToolCall("write", { path: "/tmp/x" })?.block, true);
  assert.equal(g.onToolCall("ls", {})?.block, true);
});

test("host-owned deliverable paths are write-denied even inside the write scope", () => {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "pguard-deny-")));
  fs.mkdirSync(path.join(root, "workspace", "artifacts"), { recursive: true });
  const official = path.join(root, "workspace", "artifacts", "process-mapping.json");
  fs.writeFileSync(official, "{}");
  const records: GuardRecord[] = [];
  const guard = new PathGuard({
    sessionKey: "s",
    cwd: root,
    readGlobs: [`${root}/workspace/**`],
    writeGlobs: [`${root}/workspace/**`],
    deniedWriteGlobs: [official],
    notify: (r) => records.push(r),
  });
  for (const tool of ["write", "edit"]) {
    const res = guard.onToolCall(tool, { path: "workspace/artifacts/process-mapping.json" });
    assert.equal(res?.block, true, tool);
    assert.match(res!.reason, /宿主受保护路径/);
  }
  // ../ tricks resolve to the same file and are still denied
  assert.equal(
    guard.onToolCall("write", { path: "workspace/drafts/../artifacts/process-mapping.json" })?.block,
    true,
  );
  // drafts elsewhere stay writable, and the official file stays readable
  assert.equal(guard.onToolCall("write", { path: "workspace/drafts/process-mapping.json" }), undefined);
  assert.equal(guard.onToolCall("read", { path: "workspace/artifacts/process-mapping.json" }), undefined);
  assert.equal(records.filter((r) => r.action === "denied").length, 3);
});

test("official deliverable paths are write-denied even inside workspace (host only)", () => {
  const { root } = setup();
  const records: GuardRecord[] = [];
  const guard = new PathGuard({
    sessionKey: "s",
    cwd: root,
    readGlobs: [`${root}/workspace/**`],
    writeGlobs: [`${root}/workspace/**`],
    deniedWriteGlobs: [`${root}/workspace/artifacts/process-mapping.json`],
    logFile: path.join(root, ".local", "guard2.jsonl"),
    notify: (r) => records.push(r),
  });
  for (const tool of ["write", "edit"]) {
    const res = guard.onToolCall(tool, { path: "workspace/artifacts/process-mapping.json" });
    assert.ok(res && res.block, `${tool} to official path must be blocked`);
    assert.match(String(res.reason), /宿主受保护路径/);
  }
  assert.equal(guard.onToolCall("read", { path: "workspace/artifacts/process-mapping.json" }), undefined);
  assert.equal(guard.onToolCall("write", { path: "workspace/tmp/process-mapping.json" }), undefined);
  assert.equal(records.length, 2);
});

test("stage deny_write glob workspace/artifacts/** blocks the whole subtree", () => {
  const { root } = setup();
  const guard = new PathGuard({
    sessionKey: "s",
    cwd: root,
    readGlobs: [`${root}/workspace/**`],
    writeGlobs: [`${root}/workspace/**`],
    deniedWriteGlobs: [`${root}/workspace/artifacts/**`],
    notify: () => {},
  });
  assert.equal(guard.onToolCall("write", { path: "workspace/artifacts/LCI/processes/p.json" })?.block, true);
  assert.equal(guard.onToolCall("write", { path: "workspace/artifacts/LCI/human_readable_mapping.md" })?.block, true);
  assert.equal(guard.onToolCall("write", { path: "workspace/runs/03-dataset-mapping/executor-1/LCI/p.json" }), undefined);
});

test("write to the write-root path itself is denied (must be a child path)", () => {
  const { guard, root } = setup();
  const res = guard.onToolCall("write", { path: "workspace", content: "notes" });
  assert.equal(res?.block, true);
  assert.match(res!.reason, /不能把写入根目录本身写成文件/);
  assert.equal(guard.onToolCall("write", { path: "workspace/runs/notes.md", content: "ok" }), undefined);
  // exact write-root file replace after mkdir root exists
  const rev = path.join(root, "workspace", "runs", "n", "reviewer");
  fs.mkdirSync(rev, { recursive: true });
  const g2 = new PathGuard({
    sessionKey: "s",
    cwd: root,
    readGlobs: [`${root}/workspace/**`],
    writeGlobs: [`${rev}/**`],
  });
  assert.equal(g2.onToolCall("write", { path: rev, content: "notes" })?.block, true);
  assert.equal(g2.onToolCall("write", { path: path.join(rev, "notes.md"), content: "ok" }), undefined);
});

test("private read exceptions require an explicit host grant inside the deny root", () => {
  const { root } = setup();
  const art = path.join(root, "workspace");
  const area = path.join(art, "_results", "n");
  const own = path.join(area, "one");
  const peer = path.join(area, "two");
  const guard = new PathGuard({
    sessionKey: "producer", cwd: root,
    readGlobs: [art, peer], writeGlobs: [`${art}/**`, `${own}/**`],
    deniedReadGlobs: [path.join(art, "_results/**")], readGrants: [own],
  });
  assert.equal(guard.check("read", path.join(own, "result.json")).allowed, true);
  assert.equal(guard.check("read", path.join(peer, "result.json")).allowed, false);
  assert.equal(guard.check("ls", area).allowed, false);
  assert.equal(guard.check("find", art).allowed, true);
  assert.equal(guard.check("read", art).allowed, false);
});

function resultText(result: { content: { type: string; text?: string }[] }): string {
  const [part] = result.content;
  assert.equal(part.type, "text");
  assert.equal(typeof part.text, "string");
  return part.text!;
}

test("guarded browsing prunes historical and newly created results on each execution", async t => {
  const { createGuardedReadTools } = await import("./guarded_read_tools.js");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "browse-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const art = path.join(root, "artifacts");
  const runs = path.join(root, "runs");
  const put = (rel: string, text: string) => {
    const file = path.join(root, rel);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
    return file;
  };
  put("artifacts/public.txt", "before\nPublic needle\nafter");
  put("runs/previous/results/archived.txt", "private needle");
  put("runs/current/results/authorized.txt", "authorized needle");
  put("runs/current/work/notes.txt", "public needle");
  const guard = new PathGuard({
    sessionKey: "resumed", cwd: root, readGlobs: [art, runs], writeGlobs: [`${runs}/**`],
    deniedReadGlobs: [path.join(art, "_results/**"), path.join(runs, "*/results/**")],
    readGrants: [path.join(runs, "current/results/**")],
  });
  const tools = createGuardedReadTools(root, guard);
  const list = async (dir?: string) => resultText(await tools.ls.execute("ls", { path: dir }, undefined, undefined, undefined!));
  const find = async (dir: string, pattern: string) =>
    resultText(await tools.find.execute("find", { path: dir, pattern }, undefined, undefined, undefined!));
  const grep = async (dir: string, glob?: string) =>
    resultText(await tools.grep.execute("grep", { path: dir, pattern: "needle", glob }, undefined, undefined, undefined!));
  assert.equal(await list(), "public.txt");

  const late = put("artifacts/_results/new/peer/late.txt", "private needle");
  put("runs/late[*]?!#/results/snapshot.txt", "private needle");
  put("artifacts/sub/visible.txt", "public needle");
  fs.symlinkSync(late, path.join(art, "file-alias"));
  fs.symlinkSync(path.dirname(late), path.join(art, "sub/dir-alias"));
  fs.symlinkSync(late, path.join(art, "sub/file-alias"));
  fs.symlinkSync(path.join(root, "missing"), path.join(art, "broken-link"));
  const privateDirs = [path.join(art, "_results"), path.join(runs, "previous/results")];
  const modes = privateDirs.map(dir => fs.statSync(dir).mode & 0o7777);
  try {
    for (const dir of privateDirs) fs.chmodSync(dir, 0);
    assert.deepEqual(guard.collectSafeSearchTargets(art).sort(), ["public.txt", "sub"]);
    for (const output of [await list(), await find(art, "*"), await grep(art)]) {
      assert.match(output, /public\.txt/);
      assert.doesNotMatch(output, /_results|private|alias|late\.txt|broken-link|Permission denied/);
    }
    // Observe the actual fd/rg invocations as well as their public output.
    const commands: ChildProcess[] = [];
    const calls = channel("child_process");
    const capture = (message: unknown) => commands.push((message as { process: ChildProcess }).process);
    calls.subscribe(capture);
    try {
      assert.equal(await find(art, "**/_results/**"), "No files found matching pattern");
      assert.equal(await grep(art, "_results/**"), "No matches found");
      assert.equal(await list(path.join(runs, "previous")), "(empty directory)");
      assert.equal(await grep(path.join(runs, "previous")), "No matches found");
      assert.equal(commands.length, 2);  // no rg for the empty safe frontier
      const [fd, rg] = commands.map(command => command.spawnargs);
      assert.ok(fd.some((arg, i) => arg === "-E" && fd[i + 1] === "/_results"));
      assert.deepEqual(rg.slice(rg.indexOf("--") + 1), ["needle", "sub"]);
    } finally {
      calls.unsubscribe(capture);
    }
    assert.equal(await list(path.join(runs, "current")), "results/\nwork/");
    assert.equal(await find(runs, "**/results/*.txt"), "current/results/authorized.txt");
    assert.match(await grep(runs), /current\/results\/authorized.txt:1: authorized needle/);
    assert.doesNotMatch(await grep(runs), /private|archived\.txt|snapshot\.txt/);
    for (const dir of [path.join(art, "_results"), path.join(runs, "previous/results"),
      path.join(art, "sub/dir-alias"), art + "/sub/../public.txt"]) {
      await assert.rejects(() => list(dir), /权限拒绝/);
      await assert.rejects(() => find(dir, "*"), /权限拒绝/);
      await assert.rejects(() => grep(dir), /权限拒绝/);
    }
    const result = await tools.grep.execute("grep", { pattern: "PUBLIC NEEDLE", ignoreCase: true,
      literal: true, context: 1, limit: 1, glob: "public.txt" }, undefined, undefined, undefined!);
    assert.equal(resultText(result), "public.txt-1- before\npublic.txt:2: Public needle\npublic.txt-3- after\n\n[1 matches limit reached. Use limit=2 for more, or refine pattern]");
    assert.equal(result.details?.matchLimitReached, 1);
  } finally {
    privateDirs.forEach((dir, i) => fs.chmodSync(dir, modes[i]));
  }
  const redirect = path.join(runs, "late-alias");
  fs.mkdirSync(redirect);
  fs.symlinkSync(art, path.join(redirect, "results"));
  assert.equal(await list(redirect), "(empty directory)");
  await assert.rejects(() => list(path.join(redirect, "results")), /权限拒绝/);
});

test("session installation preserves builtin metadata and wraps replacement definitions", async () => {
  const sdk = await import("@earendil-works/pi-coding-agent");
  const { installGuardedReadToolsOnSession } = await import("./guarded_read_tools.js");
  const { root } = setup();
  const guard = new PathGuard({ sessionKey: "s", cwd: root, readGlobs: [root], writeGlobs: [],
    deniedReadGlobs: [path.join(root, "docs/**")] });
  const definitions = () => [sdk.createLsToolDefinition(root), sdk.createFindToolDefinition(root),
    sdk.createGrepToolDefinition(root)] as const;
  let defs = definitions();
  const session = { getToolDefinition: (name: string) => defs.find(def => def.name === name) };
  for (let i = 0; i < 2; i++) {
    defs = definitions();
    const metadata = () => JSON.stringify(defs.map(({ name, description, parameters }) => ({ name, description, parameters })));
    const before = metadata();
    const original = defs.map(def => def.execute);
    installGuardedReadToolsOnSession(session, guard, root);
    const wrapped = defs.map(def => def.execute);
    installGuardedReadToolsOnSession(session, guard, root);
    assert.equal(metadata(), before);
    defs.forEach((def, index) => {
      assert.notEqual(def.execute, original[index]);
      assert.equal(def.execute, wrapped[index]);
    });
    const output = await defs[0].execute("ls", {}, undefined, undefined, undefined!);
    assert.doesNotMatch(resultText(output), /docs/);
  }
});

test("ls on an ancestor of allowlisted files lists the readable files (selected sources)", () => {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "pguard-files-")));
  const inputs = path.join(root, ".local", "projects", "demo", "sources");
  fs.mkdirSync(inputs, { recursive: true });
  fs.mkdirSync(path.join(root, "workspace"), { recursive: true });
  fs.writeFileSync(path.join(inputs, "reference.md"), "doc");
  fs.writeFileSync(path.join(inputs, "README.md"), "index");
  const guard = new PathGuard({
    sessionKey: "s",
    cwd: root,
    readGlobs: [`${root}/workspace/**`, path.join(inputs, "reference.md")],
    writeGlobs: [`${root}/workspace/**`],
  });
  assert.equal(guard.onToolCall("read", { path: ".local/projects/demo/sources/reference.md" }), undefined);
  for (const dir of [".local/projects/demo/", ".local/projects/demo/sources"]) {
    const res = guard.onToolCall("ls", { path: dir });
    assert.equal(res?.block, true);
    assert.match(res!.reason, /该目录不可列出；可直接 read 的文件：/);
    assert.ok(res!.reason.includes(path.join(inputs, "reference.md")));
    assert.ok(!res!.reason.includes("README.md"));
    assert.ok(!res!.reason.includes("不需要自己读取"));
  }
  // Unrelated denied directories keep the generic message.
  fs.mkdirSync(path.join(root, "docs"), { recursive: true });
  const other = guard.onToolCall("ls", { path: "docs" });
  assert.match(other!.reason, /读取路径不在允许范围内/);
});

test("v6 O7: a write glob without /** grants exactly that file, never its parent or siblings", () => {
  const { root } = setup();
  const art = path.join(root, "workspace/artifacts");
  const file = path.join(art, "foreground/foreground.json");
  const dir = path.join(art, "mapping/LCI");
  const g = new PathGuard({ sessionKey: "s", cwd: root, readGlobs: [`${art}/**`], writeGlobs: [file, `${dir}/**`] });
  assert.equal(g.check("write", file).allowed, true);
  assert.equal(g.check("write", path.join(art, "foreground/other.json")).allowed, false);
  assert.equal(g.check("write", path.join(art, "foreground")).allowed, false);
  assert.equal(g.check("write", path.join(dir, "processes/a.json")).allowed, true);
  assert.equal(g.check("write", path.join(art, "mapping/mapping.json")).allowed, false);
});

test("v6 O5: runs/<wf>/<node>/* is denied except the agent's own dir and message grants", () => {
  const { root } = setup();
  const ws = path.join(root, "workspace");
  const node = path.join(ws, "runs/full-lca/lca-mapping");
  for (const rel of ["mapper/notes.md", "reviewer/notes.md", "messages/001-orchestrator-to-mapper.json"]) {
    fs.mkdirSync(path.dirname(path.join(node, rel)), { recursive: true });
    fs.writeFileSync(path.join(node, rel), "x");
  }
  const g = new PathGuard({
    sessionKey: "s", cwd: root, workspaceRoot: ws,
    readGlobs: [`${node}/mapper/**`, `${node}/reviewer/notes.md`], writeGlobs: [`${node}/mapper/**`],
    deniedReadGlobs: [`${node}/*/**`], readGrants: [`${node}/mapper/**`, `${node}/reviewer/notes.md`],
  });
  assert.equal(g.check("read", path.join(node, "mapper/notes.md")).allowed, true);
  assert.equal(g.check("read", path.join(node, "reviewer/notes.md")).allowed, true);
  assert.equal(g.check("read", path.join(node, "messages/001-orchestrator-to-mapper.json")).allowed, false);
});
