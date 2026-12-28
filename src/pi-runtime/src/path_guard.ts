/**
 * Path whitelist for Pi worker file tools (issue #27, REFACTOR_PLAN §7).
 *
 * read/grep/find/ls must stay inside the read roots; write/edit inside the write roots.
 * Paths are resolved to absolute real paths (symlinks followed; for targets that do not
 * exist yet, the deepest existing ancestor is realpath'd) before comparison, so `../`
 * and symlink escapes are caught. bash is not blocked: every command is logged and
 * paths outside the read scope are flagged (a real sandbox is future work).
 *
 * Scopes come only from the launch spec (core computes Scope in src/backend/workflow/access.py).
 * deniedWriteGlobs (host-protected paths) beat writeGlobs.
 * harness-arch-v6 (D22, O7): a write glob "<dir>/**" grants the dir's contents; a glob without "/**" grants
 * exactly that file (never its parent). readGrants (own agent dir + message ``files``, D12 O5) pierce
 * deniedReadGlobs.
 * Empty scopes deny everything (fail closed).
 */
import type { SessionLaunchSpec } from "./spec.generated.js";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export const READ_TOOLS = new Set(["read", "grep", "find", "ls"]);
const BROWSE_TOOLS = new Set(["grep", "find", "ls"]);
export const WRITE_TOOLS = new Set(["write", "edit"]);

export interface GuardRecord {
  ts: string;
  session_key: string;
  tool: string;
  action: "denied" | "bash_command";
  requested_path?: string;
  resolved_path?: string;
  reason?: string;
  command?: string;
  out_of_scope?: { requested: string; resolved: string }[];
}

export interface PathGuardOptions {
  sessionKey: string;
  cwd: string;
  workspaceRoot?: string;
  readGlobs: string[];
  writeGlobs: string[];
  /** Write-denied even inside writeGlobs (host-protected paths). */
  deniedWriteGlobs?: string[];
  deniedReadGlobs?: string[];
  readGrants?: string[];
  /** Where denial / bash records are appended (JSONL). */
  logFile?: string;
  /** Extra live sink (e.g. turn.event to the host). */
  notify?: (record: GuardRecord) => void;
}

/** Real path of `p`; for a missing target, realpath the deepest existing ancestor. */
function resolveExistingAncestor(p: string, strict: boolean): string | undefined {
  let current = path.resolve(p);
  const rest: string[] = [];
  for (;;) {
    try {
      const real = fs.realpathSync.native(current);
      return rest.length ? path.join(real, ...rest.reverse()) : real;
    } catch (error) {
      if (strict && ((error as NodeJS.ErrnoException).code !== "ENOENT" ||
          fs.lstatSync(current, { throwIfNoEntry: false })?.isSymbolicLink())) return undefined;
      const parent = path.dirname(current);
      if (parent === current) {
        return path.resolve(p);
      }
      rest.push(path.basename(current));
      current = parent;
    }
  }
}

export function realResolve(p: string): string {
  return resolveExistingAncestor(p, false)!;
}

/** Mirror Pi's own path handling: strip a leading '@', expand '~', resolve against cwd. */
export function toAbsolute(raw: string, cwd: string): string {
  let p = raw.trim();
  if (p.startsWith("@")) p = p.slice(1);
  if (p === "~") p = os.homedir();
  else if (p.startsWith("~/")) p = path.join(os.homedir(), p.slice(2));
  return path.resolve(cwd, p);
}

/** "<dir>/**" (or "<dir>") becomes the real path of <dir>. */
export function rootsFromGlobs(globs: string[]): string[] {
  return globs
    .map((g) => g.replace(/\/\*\*$/, "").replace(/\/+$/, "") || "/")
    .map((g) => realResolve(g));
}

export function isInside(target: string, roots: string[]): boolean {
  return roots.some((root) => {
    const rel = path.relative(root, target);
    return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
  });
}

/** True only for a path strictly under a root (not the root itself). Write tools must not replace a write-root directory with a file. */
export function isStrictlyInside(target: string, roots: string[]): boolean {
  return roots.some((root) => {
    const rel = path.relative(root, target);
    return rel !== "" && !rel.startsWith("..") && !path.isAbsolute(rel);
  });
}

export interface CheckResult {
  allowed: boolean;
  requested: string;
  resolved: string;
  reason?: string;
  /** Denied directory that contains allowlisted files: the reason lists them instead of the roots. */
  readableFiles?: string[];
}

const MAX_LISTED_FILES = 20;

export class PathGuard {
  readonly readRoots: string[];
  readonly writeRoots: string[];
  readonly deniedReadRoots: string[];
  readonly readGrantRoots: string[];
  /** Exact-file write grants (O7). */
  readonly writeFiles: string[];
  readonly deniedWriteRoots: string[];
  private readonly workspaceBase: string;
  private readonly realBase: string;

  static fromLaunchSpec(spec: SessionLaunchSpec, sinks: Pick<PathGuardOptions, "logFile" | "notify"> = {}): PathGuard {
    const policy = spec.permission_policy;
    return new PathGuard({
      sessionKey: spec.session_key,
      cwd: spec.turn_context.engine === "lca" && typeof spec.turn_context.workspace_root === "string"
        ? spec.turn_context.workspace_root : spec.resource_bindings.project_root,
      workspaceRoot: typeof spec.turn_context.workspace_root === "string" ? spec.turn_context.workspace_root : undefined,
      readGlobs: policy.allowed_read_globs,
      writeGlobs: policy.allowed_write_globs,
      deniedWriteGlobs: policy.denied_write_globs,
      deniedReadGlobs: policy.denied_read_globs,
      readGrants: policy.read_grants,
      ...sinks,
    });
  }

  constructor(private readonly opts: PathGuardOptions) {
    const base = path.resolve(opts.workspaceRoot ?? opts.cwd);
    const realBase = realResolve(base);
    this.workspaceBase = base;
    this.realBase = realBase;
    const invalidGrants = new Set<string>();
    this.readGrantRoots = [];
    for (const glob of opts.readGrants ?? []) {
      const root = path.resolve(base, glob.replace(/\/\*\*$/, ""));
      const resolved = realResolve(root);
      const expected = isInside(root, [base]) ? path.join(realBase, path.relative(base, root)) : root;
      if (resolved === expected) this.readGrantRoots.push(resolved);
      else invalidGrants.add(root);
    }
    // A redirected grant may also occur verbatim in the ordinary read/write policy.
    const validRoot = (glob: string) => !invalidGrants.has(path.resolve(base, glob.replace(/\/\*\*$/, "")));
    this.readRoots = rootsFromGlobs(opts.readGlobs.filter(validRoot));
    // Anything writable is also readable.
    const writeGlobs = opts.writeGlobs.filter(validRoot);
    this.writeRoots = rootsFromGlobs(writeGlobs.filter((g) => g.endsWith("/**")));
    this.writeFiles = rootsFromGlobs(writeGlobs.filter((g) => !g.endsWith("/**")));
    const denies = opts.deniedReadGlobs ?? [];
    this.deniedReadRoots = [...new Set([...rootsFromGlobs(denies),
      ...denies.map(glob => this.workspacePath(path.resolve(base, glob.replace(/\/\*\*$/, ""))))])];
    this.deniedWriteRoots = rootsFromGlobs(opts.deniedWriteGlobs ?? []);
  }

  private workspacePath(absolute: string): string {
    return isInside(absolute, [this.workspaceBase])
      ? path.join(this.realBase, path.relative(this.workspaceBase, absolute)) : absolute;
  }

  private allowedByDenies(target: string, browse: boolean): boolean {
    const requested = target.split(path.sep);
    for (const pattern of this.deniedReadRoots) {
      // A single "*" component matches a run key, including ones created after launch.
      const parts = pattern.split(path.sep);
      if (!parts.every((part, i) => i >= requested.length || part === "*" || part === requested[i])) continue;
      if (requested.length < parts.length) {
        if (browse) continue;  // the browsing executor prunes protected children
        return false;
      }
      const deny = requested.slice(0, parts.length).join(path.sep);
      const granted = this.readGrantRoots.some(root => isInside(target, [root]) &&
        (isStrictlyInside(root, [deny]) || (parts.includes("*") && root === deny)));
      if (!granted) return false;
    }
    return true;
  }

  canRead(target: string): boolean {
    return isInside(target, [...this.readRoots, ...this.writeRoots, ...this.writeFiles]) &&
      this.allowedByDenies(target, false);
  }

  canBrowse(target: string): boolean {
    return isInside(target, [...this.readRoots, ...this.writeRoots, ...this.writeFiles]) &&
      this.allowedByDenies(target, true);
  }

  hasDeniedDescendant(dirPath: string): boolean {
    const parent = realResolve(dirPath).split(path.sep);
    return this.deniedReadRoots.some(pattern => {
      const parts = pattern.split(path.sep);
      return parent.length < parts.length && parent.every((part, i) => parts[i] === "*" || parts[i] === part);
    });
  }

  canTraverseEntry(entryPath: string, opts: { followDirSymlink?: boolean } = {}): boolean {
    try {
      // A symlink cannot make a protected entry name visible by pointing at a public file.
      if (!this.allowedByDenies(this.workspacePath(entryPath), true)) return false;
      const stat = fs.lstatSync(entryPath);
      const resolved = fs.realpathSync.native(entryPath);
      if (stat.isSymbolicLink()) {
        return this.canRead(resolved) && (opts.followDirSymlink !== false || !fs.statSync(resolved).isDirectory());
      }
      return stat.isDirectory() ? this.canBrowse(resolved) : this.canRead(resolved);
    } catch {
      return false;
    }
  }

  private partitionSearchTree(searchPath: string): { excluded: string[]; targets: string[] } {
    const excluded: string[] = [];
    const targets: string[] = [];
    const visit = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const child = path.join(dir, entry.name);
        const relative = path.relative(searchPath, child);
        if (!this.canTraverseEntry(child, { followDirSymlink: false })) {
          excluded.push(relative);
        } else if (entry.isDirectory() && this.hasDeniedDescendant(child)) {
          visit(child);
        } else if (entry.isDirectory() || entry.isFile()) {
          // Like rg's recursive walk, do not promote symlinks or devices to explicit operands.
          targets.push(relative);
        }
      }
    };
    visit(searchPath);
    return { excluded, targets };
  }

  collectExcludedRelatives(searchPath: string): string[] {
    return this.partitionSearchTree(searchPath).excluded;
  }

  collectSafeSearchTargets(searchPath: string): string[] {
    return this.partitionSearchTree(searchPath).targets;
  }

  check(tool: string, rawPath: string | undefined): CheckResult {
    const requested = rawPath && rawPath.trim() ? rawPath : ".";
    const absolute = toAbsolute(requested, this.opts.cwd);
    const resolved = resolveExistingAncestor(absolute, !WRITE_TOOLS.has(tool) && this.deniedReadRoots.length > 0);
    if (!resolved) return { allowed: false, requested, resolved: absolute, reason: "无法解析读取路径" };
    if (WRITE_TOOLS.has(tool)) {
      if (isInside(resolved, this.deniedWriteRoots)) {
        return {
          allowed: false,
          requested,
          resolved,
          reason: "这是宿主受保护路径，禁止通过文件工具直接写入",
        };
      }
      if (isStrictlyInside(resolved, this.writeRoots) || this.writeFiles.includes(resolved)) {
        return { allowed: true, requested, resolved };
      }
      if (isInside(resolved, this.writeRoots)) {
        return {
          allowed: false,
          requested,
          resolved,
          reason: `不能把写入根目录本身写成文件，请写到其下的子路径（如 notes.md；允许根：${this.writeRoots.join(", ") || "无"}）`,
        };
      }
      return {
        allowed: false,
        requested,
        resolved,
        reason: `写入路径不在允许范围内（允许：${[...this.writeRoots, ...this.writeFiles].join(", ") || "无"}）`,
      };
    }
    const traversesParent = this.deniedReadRoots.length > 0 && requested.split(path.sep).includes("..");
    const browse = BROWSE_TOOLS.has(tool);
    if (!traversesParent && this.allowedByDenies(this.workspacePath(absolute), browse) &&
        (browse ? this.canBrowse(resolved) : this.canRead(resolved))) {
      return { allowed: true, requested, resolved };
    }
    const readableFiles = this.readableFilesUnder(resolved);
    if (readableFiles.length) {
      return {
        allowed: false,
        requested,
        resolved,
        readableFiles,
        reason: `该目录不可列出；可直接 read 的文件：${readableFiles.join(", ")}`,
      };
    }
    return {
      allowed: false,
      requested,
      resolved,
      reason: `读取路径不在允许范围内（允许：${this.readRoots.join(", ") || "无"}）`,
    };
  }

  /** Allowlisted single-file read roots strictly under `dir` (e.g. knowledge inputs). */
  readableFilesUnder(dir: string): string[] {
    const out: string[] = [];
    for (const root of this.readRoots) {
      if (out.length >= MAX_LISTED_FILES) break;
      if (!isStrictlyInside(root, [dir])) continue;
      try {
        if (fs.statSync(root).isFile() && this.canRead(root)) out.push(root);
      } catch {
        // missing root: nothing to list
      }
    }
    return out;
  }

  /** Default directory for grep/find/ls called without a path. */
  defaultSearchRoot(): string | null {
    return this.readRoots.find(root => this.canBrowse(root)) ?? this.writeRoots.find(root => this.canBrowse(root)) ?? null;
  }

  record(entry: Omit<GuardRecord, "ts" | "session_key">): void {
    const full: GuardRecord = { ts: new Date().toISOString(), session_key: this.opts.sessionKey, ...entry };
    if (this.opts.logFile) {
      try {
        fs.mkdirSync(path.dirname(this.opts.logFile), { recursive: true });
        fs.appendFileSync(this.opts.logFile, JSON.stringify(full) + "\n");
      } catch {
        // logging is best effort
      }
    }
    try {
      this.opts.notify?.(full);
    } catch {
      // ignore
    }
  }

  /** Returns a block result for out-of-scope file tool calls, or undefined to allow. */
  onToolCall(toolName: string, input: Record<string, unknown>): { block: true; reason: string } | undefined {
    if (toolName === "bash") {
      const command = String(input.command ?? "");
      const flagged = this.bashOutOfScope(command);
      this.record({ tool: "bash", action: "bash_command", command, out_of_scope: flagged.length ? flagged : undefined });
      return undefined;
    }
    if (!READ_TOOLS.has(toolName) && !WRITE_TOOLS.has(toolName)) {
      return undefined;
    }
    let raw = typeof input.path === "string" ? input.path : undefined;
    if (!raw && READ_TOOLS.has(toolName) && toolName !== "read") {
      // grep/find/ls default to cwd (project root); point them at the workspace instead.
      const fallback = this.defaultSearchRoot();
      if (fallback) {
        input.path = fallback;
        raw = fallback;
      }
    }
    const result = this.check(toolName, raw);
    if (result.allowed) return undefined;
    this.record({
      tool: toolName,
      action: "denied",
      requested_path: result.requested,
      resolved_path: result.resolved,
      reason: result.reason,
    });
    const tail = result.readableFiles?.length ? "" : "其余资料已由宿主注入提示词，不需要自己读取。";
    return {
      block: true,
      reason: `权限拒绝：${toolName} ${result.requested} -> ${result.resolved}。${result.reason}。${tail}`,
    };
  }

  /** Path-like tokens in a shell command that resolve outside the read scope. */
  bashOutOfScope(command: string): { requested: string; resolved: string }[] {
    const out: { requested: string; resolved: string }[] = [];
    const tokens = command.match(/(?:[^\s"'`;|&<>()]+)/g) ?? [];
    for (let token of tokens) {
      token = token.replace(/^[A-Za-z_][A-Za-z0-9_]*=/, "");
      if (!(token.includes("/") || token === ".." || token.startsWith("~"))) continue;
      if (/^[a-z]+:\/\//i.test(token)) continue;
      // Interpreter / system binaries are not data reads.
      if (/^\/(usr|bin|sbin|lib|lib64|etc\/alternatives|dev\/null|proc\/self)\b/.test(token)) continue;
      const resolved = realResolve(toAbsolute(token, this.opts.cwd));
      if (!this.check("read", resolved).allowed) {
        out.push({ requested: token, resolved });
      }
    }
    return out;
  }
}
