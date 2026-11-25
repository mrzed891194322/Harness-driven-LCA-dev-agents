import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import {
  createFindToolDefinition, createGrepToolDefinition, createLsToolDefinition,
  DEFAULT_MAX_BYTES, formatSize, getAgentDir, truncateHead, truncateLine,
  type GrepToolDetails, type GrepToolInput,
} from "@earendil-works/pi-coding-agent";
import { PathGuard, realResolve } from "./path_guard.js";

function binary(name: "fd" | "rg"): string {
  const names = name === "fd" ? ["fd", "fdfind"] : ["rg"];
  const dirs = [path.join(getAgentDir(), "bin"), ...(process.env.PATH ?? "").split(path.delimiter)];
  for (const dir of dirs.filter(path.isAbsolute)) {
    for (const command of names) {
      const candidate = path.join(dir, command + (process.platform === "win32" ? ".exe" : ""));
      try {
        fs.accessSync(candidate, fs.constants.X_OK);
        return candidate;
      } catch { /* try the next installed binary */ }
    }
  }
  throw new Error(`${name} is not available`);
}

// Stop after the requested number of authorized results, including for large trees.
function scan(name: "fd" | "rg", args: string[], cwd: string, signal: AbortSignal | undefined,
              separator: string, visit: (record: string) => boolean): Promise<void> {
  return new Promise((resolve, reject) => {
    const child = spawn(binary(name), args, { cwd, signal, stdio: ["ignore", "pipe", "pipe"] });
    let pending = "";
    let stderr = "";
    let stopped = false;
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", chunk => { stderr += chunk; });
    child.on("error", reject);
    child.stdout.on("data", (chunk: string) => {
      if (stopped) return;
      const records = (pending + chunk).split(separator);
      pending = records.pop()!;
      try {
        for (const record of records) {
          if (record && !visit(record)) {
            stopped = true;
            child.kill();
            break;
          }
        }
      } catch (err) {
        stopped = true;
        child.kill();
        reject(err);
      }
    });
    child.on("close", code => {
      if (signal?.aborted) reject(new Error("Operation aborted"));
      else if (!stopped && code !== 0 && !(name === "rg" && code === 1)) {
        reject(new Error(stderr.trim() || `${name} exited with code ${code}`));
      } else resolve();
    });
  });
}

function fdArgs(root: string, pattern: string, guard: PathGuard): string[] {
  const args = ["--glob", "--color=never", "--hidden", "--print0"];
  let dir = root;
  while (!fs.existsSync(path.join(dir, ".git"))) {
    const parent = path.dirname(dir);
    if (parent === dir) {
      args.push("--no-require-git");
      break;
    }
    dir = parent;
  }
  if (guard.hasDeniedDescendant(root)) {
    for (const rel of guard.collectExcludedRelatives(root)) {
      const literal = rel.split(path.sep).join("/").replace(/[\\*?\[\]!#]/g, "\\$&");
      args.push("-E", "/" + literal);
    }
  }
  if (pattern.includes("/")) {
    args.push("--full-path");
    if (!pattern.startsWith("/") && !pattern.startsWith("**/")) pattern = "**/" + pattern;
  }
  return [...args, "--", pattern, "."];
}

const noMatches = () => ({ content: [{ type: "text" as const, text: "No matches found" }], details: undefined });

async function grepTargets(root: string, input: GrepToolInput, guard: PathGuard, signal?: AbortSignal) {
  const { pattern, glob, ignoreCase, literal } = input;
  const context = Math.max(0, input.context ?? 0);
  const limit = Math.max(1, input.limit ?? 100);
  const targets = guard.collectSafeSearchTargets(root).filter(rel => {
    if (!glob || fs.lstatSync(path.join(root, rel)).isDirectory()) return true;
    return path.matchesGlob(glob.includes("/") ? rel : path.basename(rel), glob);
  });
  if (!targets.length) return noMatches();
  const args = ["--json", "--line-number", "--color=never", "--hidden", "--no-follow"];
  if (ignoreCase) args.push("--ignore-case");
  if (literal) args.push("--fixed-strings");
  if (glob) args.push("--glob", glob);
  args.push("--", pattern, ...targets.map(rel => rel === "-" ? "./-" : rel));
  const matches: { file: string; number: number; text?: string }[] = [];
  await scan("rg", args, root, signal, "\n", record => {
    const { type, data } = JSON.parse(record);
    if (type === "match" && typeof data.path?.text === "string" && typeof data.line_number === "number") {
      const file = path.resolve(root, data.path.text);
      if (guard.canRead(realResolve(file))) matches.push({ file, number: data.line_number, text: data.lines.text });
    }
    return matches.length < limit;
  });
  if (!matches.length) return noMatches();

  const lines: string[] = [];
  const cache = new Map<string, string[]>();
  const details: GrepToolDetails = {};
  const append = (prefix: string, line: string) => {
    const { text, wasTruncated } = truncateLine(line);
    if (wasTruncated) details.linesTruncated = true;
    lines.push(prefix + text);
  };
  for (const match of matches) {
    if (!guard.canRead(realResolve(match.file))) continue;
    const rel = path.relative(root, match.file).split(path.sep).join("/");
    if (context <= 0 && match.text !== undefined) {
      append(`${rel}:${match.number}: `, match.text.replace(/\r\n/g, "\n").replace(/\r/g, "").replace(/\n$/, ""));
    } else {
      let contents = cache.get(match.file);
      if (!contents) {
        try { contents = (await fs.promises.readFile(match.file, "utf8")).split(/\r\n|\r|\n/); }
        catch { contents = []; }
        cache.set(match.file, contents);
      }
      if (!contents.length) lines.push(`${rel}:${match.number}: (unable to read file)`);
      for (let i = Math.max(1, match.number - context); i <= Math.min(contents.length, match.number + context); i++) {
        append(i === match.number ? `${rel}:${i}: ` : `${rel}-${i}- `, contents[i - 1]);
      }
    }
  }
  if (!lines.length) return noMatches();
  const truncation = truncateHead(lines.join("\n"), { maxLines: Number.MAX_SAFE_INTEGER });
  const notices: string[] = [];
  if (matches.length >= limit) {
    details.matchLimitReached = limit;
    notices.push(`${limit} matches limit reached. Use limit=${limit * 2} for more, or refine pattern`);
  }
  if (truncation.truncated) {
    details.truncation = truncation;
    notices.push(`${formatSize(DEFAULT_MAX_BYTES)} limit reached`);
  }
  if (details.linesTruncated) notices.push("Some lines truncated to 500 chars. Use read tool to see full lines");
  const text = truncation.content + (notices.length ? `\n\n[${notices.join(". ")}]` : "");
  return { content: [{ type: "text" as const, text }], details: notices.length ? details : undefined };
}

export function createGuardedReadTools(cwd: string, guard: PathGuard) {
  const checked = (tool: string, raw?: string) => {
    const result = guard.check(tool, raw || guard.defaultSearchRoot() || ".");
    if (!result.allowed) throw new Error(`权限拒绝：${tool} ${result.requested}`);
    return result.resolved;
  };
  const ls = createLsToolDefinition(cwd, { operations: {
    exists: p => fs.existsSync(checked("ls", p)),
    stat: p => fs.promises.stat(checked("ls", p)),
    readdir: async dir => (await fs.promises.readdir(checked("ls", dir)))
      .filter(name => guard.canTraverseEntry(path.join(dir, name), { followDirSymlink: true })),
  } });
  const baseLs = ls.execute;
  ls.execute = async (id, input, signal, update, ctx) =>
    baseLs(id, { ...input, path: checked("ls", input.path) }, signal, update, ctx);

  const find = createFindToolDefinition(cwd);
  find.execute = async (id, input, signal, update, ctx) => {
    const ops = {
      exists: (p: string) => fs.existsSync(checked("find", p)),
      glob: async (pattern: string, p: string, { limit }: { limit: number }) => {
        const root = checked("find", p);
        const results: string[] = [];
        await scan("fd", fdArgs(root, pattern, guard), root, signal, "\0", candidate => {
          if (guard.canTraverseEntry(path.resolve(root, candidate), { followDirSymlink: false })) {
            results.push(candidate.replace(/^\.\//, ""));
          }
          return results.length < limit;
        });
        return results;
      },
    };
    return createFindToolDefinition(cwd, { operations: ops }).execute(
      id, { ...input, path: checked("find", input.path) }, signal, update, ctx);
  };

  const grep = createGrepToolDefinition(cwd, { operations: {
    isDirectory: p => {
      if (!guard.canRead(realResolve(p))) throw new Error("权限拒绝");
      return fs.statSync(p).isDirectory();
    },
    readFile: p => {
      if (!guard.canRead(realResolve(p))) throw new Error("权限拒绝");
      return fs.promises.readFile(p, "utf8");
    },
  } });
  const baseGrep = grep.execute;
  grep.execute = async (id, input, signal, update, ctx) => {
    if (signal?.aborted) throw new Error("Operation aborted");
    const root = checked("grep", input.path);
    if (guard.hasDeniedDescendant(root)) return grepTargets(root, input, guard, signal);
    return baseGrep(id, { ...input, path: root }, signal, update, ctx);
  };
  return { ls, find, grep };
}

type BrowseName = keyof ReturnType<typeof createGuardedReadTools>;
type SessionLike = { getToolDefinition(name: string): { execute: unknown } | undefined };
const installed = new WeakMap<object, PathGuard>();

export function installGuardedReadToolsOnSession(session: SessionLike, guard: PathGuard, cwd: string): void {
  const tools = createGuardedReadTools(cwd, guard);
  for (const name of Object.keys(tools) as BrowseName[]) {
    const definition = session.getToolDefinition(name);
    if (definition && installed.get(definition) !== guard) {
      // The SDK's live registry dispatches through definition.execute on every invocation.
      definition.execute = tools[name].execute;
      installed.set(definition, guard);
    }
  }
}
