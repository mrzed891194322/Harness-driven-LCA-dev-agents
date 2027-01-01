import fs from "node:fs";
import path from "node:path";
import type { ModelProfile } from "./types.js";

/**
 * Pi auth.json credential shapes (see @earendil-works/pi-ai Auth types):
 * - api_key: { type: "api_key", key }
 * - oauth:  { type: "oauth", access, refresh, expires, ... }
 */
export type PiAuthEntry = Record<string, unknown> & {
  type?: string;
  key?: string;
  apiKey?: string;
  access?: string;
  refresh?: string;
  expires?: number;
};

/** Pi auth.json: top-level map of providerId → credential. */
export type PiAuthFile = Record<string, PiAuthEntry>;

export type PiModelsFile = {
  providers?: Record<string, Record<string, unknown>>;
};

export function readPiAuthFile(authPath: string): PiAuthFile {
  if (!fs.existsSync(authPath)) {
    return {};
  }
  try {
    const raw = JSON.parse(fs.readFileSync(authPath, "utf8")) as unknown;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      return {};
    }
    const obj = raw as Record<string, unknown>;
    return normalizeAuthMap(obj);
  } catch {
    return {};
  }
}

function normalizeAuthMap(input: Record<string, unknown>): PiAuthFile {
  const out: PiAuthFile = {};
  for (const [provider, value] of Object.entries(input)) {
    if (!provider || provider === "providers") {
      continue;
    }
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      continue;
    }
    const entry = value as Record<string, unknown>;
    const type = String(entry.type || "").trim();
    if (type === "oauth" || entry.access || entry.refresh) {
      const access = String(entry.access ?? "").trim();
      const refresh = String(entry.refresh ?? "").trim();
      if (!access && !refresh) {
        continue;
      }
      out[provider] = { ...entry, type: "oauth" };
      continue;
    }
    const key = String(entry.key ?? entry.apiKey ?? "").trim();
    if (!key) {
      continue;
    }
    out[provider] = {
      type: String(entry.type || "api_key"),
      key,
    };
  }
  return out;
}

function chmod600(filePath: string): void {
  try {
    fs.chmodSync(filePath, 0o600);
  } catch {
    // Ignore chmod failures on unusual filesystems.
  }
}

/** Create the canonical auth file with mode 0600 if it does not exist. */
export function ensureCanonicalAuthFile(source: string): void {
  fs.mkdirSync(path.dirname(source), { recursive: true, mode: 0o700 });
  if (!fs.existsSync(source)) {
    fs.writeFileSync(source, "{}\n", { encoding: "utf8", mode: 0o600 });
    chmod600(source);
  }
}

export function symlinkPointsTo(dest: string, source: string): boolean {
  try {
    const st = fs.lstatSync(dest);
    if (!st.isSymbolicLink()) {
      return false;
    }
    const target = path.resolve(path.dirname(dest), fs.readlinkSync(dest));
    return fs.realpathSync(target) === fs.realpathSync(source);
  } catch {
    return false;
  }
}

function replaceWithSymlink(dest: string, source: string): void {
  const absSource = path.resolve(source);
  if (symlinkPointsTo(dest, absSource)) {
    return;
  }
  try {
    fs.lstatSync(dest);
    fs.rmSync(dest, { force: true });
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    if (code && code !== "ENOENT") {
      throw error;
    }
  }
  fs.symlinkSync(absSource, dest);
}

/**
 * Point agentDir/auth.json at the shared canonical pi-auth.json so pi-ai
 * token refreshes write back to the single source of truth (and share the
 * FileAuthStorageBackend / proper-lockfile lock via realpath).
 */
export function materializeAuthJson(
  credentialsDir: string | undefined,
  agentDir: string,
): string {
  const dest = path.join(agentDir, "auth.json");
  fs.mkdirSync(agentDir, { recursive: true, mode: 0o700 });
  if (!credentialsDir) {
    if (!fs.existsSync(dest)) {
      fs.writeFileSync(dest, "{}\n", { encoding: "utf8", mode: 0o600 });
      chmod600(dest);
    }
    return dest;
  }
  const source = path.join(credentialsDir, "pi-auth.json");
  ensureCanonicalAuthFile(source);
  replaceWithSymlink(dest, source);
  return dest;
}

function positiveInt(value: unknown): number | undefined {
  return typeof value === "number" && Number.isInteger(value) && value > 0 ? value : undefined;
}

export function readPiModelsFile(modelsPath: string): PiModelsFile {
  if (!fs.existsSync(modelsPath)) {
    return {};
  }
  try {
    const raw = JSON.parse(fs.readFileSync(modelsPath, "utf8")) as unknown;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      return {};
    }
    return raw as PiModelsFile;
  } catch {
    return {};
  }
}

/** Official ChatGPT OAuth resource; tokens are audience-locked here. */
export const OPENAI_CHATGPT_BASE_URL = "https://api.openai.com/v1";

/** True when this credential is Sign-in-with-ChatGPT (not a metered API key). */
export function isChatGPTSubscriptionOAuth(entry: PiAuthEntry | undefined): boolean {
  if (!entry || entry.type !== "oauth") {
    return false;
  }
  const scopes = entry.scopes;
  if (Array.isArray(scopes) && scopes.some((s) => String(s) === "chatgpt.tokens.use.direct")) {
    return true;
  }
  // Older/partial writes may omit scopes; treat plain openai oauth as subscription.
  return Boolean(String(entry.access ?? "").trim() || String(entry.refresh ?? "").trim());
}

/**
 * ChatGPT OAuth tokens only work against api.openai.com/v1. Drop foreign baseUrl
 * overrides (e.g. api proxies) so runs do not send the subscription token elsewhere.
 */
export function stripIncompatibleOpenAIBaseUrl(
  providers: Record<string, Record<string, unknown>>,
  auth: PiAuthFile,
): void {
  if (!isChatGPTSubscriptionOAuth(auth.openai)) {
    return;
  }
  const cfg = providers.openai;
  if (!cfg || typeof cfg !== "object") {
    return;
  }
  const baseUrl = String(cfg.baseUrl ?? "").trim();
  if (!baseUrl) {
    return;
  }
  const normalized = baseUrl.replace(/\/+$/, "");
  if (normalized === OPENAI_CHATGPT_BASE_URL) {
    return;
  }
  delete cfg.baseUrl;
}

/**
 * Build agent models.json from Pi's documented shape:
 * - Compatible endpoint: providers.<id> = { baseUrl, api, apiKey?, models[] }
 * - Built-in override: providers.<id> = { baseUrl } (no models → keep catalog)
 * See pi-coding-agent docs/models.md § Configure a compatible endpoint.
 */
export function materializeModelsJson(
  profile: ModelProfile | undefined,
  agentDir: string,
  credentialsDir?: string,
): string | null {
  const providers: Record<string, Record<string, unknown>> = {};

  if (credentialsDir) {
    const stored = readPiModelsFile(path.join(credentialsDir, "pi-models.json"));
    for (const [id, cfg] of Object.entries(stored.providers ?? {})) {
      if (cfg && typeof cfg === "object") {
        providers[id] = { ...cfg };
      }
    }
    const auth = readPiAuthFile(path.join(credentialsDir, "pi-auth.json"));
    stripIncompatibleOpenAIBaseUrl(providers, auth);
  }

  if (profile) {
    const apiType = (profile.api_type || "").trim();
    const baseUrl = (profile.base_url || "").trim();
    const provider = (profile.provider || "custom").trim() || "custom";
    const modelId = (profile.model_id || "").trim();
    if (apiType || baseUrl) {
      const existing = providers[provider] ? { ...providers[provider] } : {};
      if (baseUrl) {
        existing.baseUrl = baseUrl;
      }
      if (apiType) {
        existing.api = apiType;
      }
      // Custom/compatible endpoint: register the profile model.
      // Built-in baseUrl-only override: omit models so catalog stays.
      if (apiType && modelId) {
        const entry: Record<string, unknown> = {
          id: modelId,
          name: profile.display_name || modelId,
        };
        // Optional limits from model_profiles (parameters.max_tokens /
        // parameters.context_window). Omitted fields keep Pi defaults
        // (maxTokens 16384, contextWindow 128000).
        const params = (profile.parameters ?? {}) as Record<string, unknown>;
        const maxTokens = positiveInt(params.max_tokens);
        const contextWindow = positiveInt(params.context_window);
        if (maxTokens !== undefined) {
          entry.maxTokens = maxTokens;
        }
        if (contextWindow !== undefined) {
          entry.contextWindow = contextWindow;
        }
        existing.models = [entry];
        if (!existing.apiKey) {
          // Pi docs: dummy key makes local servers (Ollama) available.
          existing.apiKey = "local";
        }
      }
      providers[provider] = existing;
    }
  }

  if (!Object.keys(providers).length) {
    const existing = path.join(agentDir, "models.json");
    if (fs.existsSync(existing)) {
      return existing;
    }
    return null;
  }

  fs.mkdirSync(agentDir, { recursive: true });
  const dest = path.join(agentDir, "models.json");
  fs.writeFileSync(dest, `${JSON.stringify({ providers }, null, 2)}\n`, "utf8");
  return dest;
}

export function providerHasKey(auth: PiAuthFile, provider: string): boolean {
  return providerHasAuth(auth, provider);
}

/** True when api_key or oauth credential is present (Pi auth.json). */
export function providerHasAuth(auth: PiAuthFile, provider: string): boolean {
  const entry = auth[provider];
  if (!entry) {
    return false;
  }
  if (entry.type === "oauth" || entry.access || entry.refresh) {
    return Boolean(String(entry.access ?? "").trim() || String(entry.refresh ?? "").trim());
  }
  return Boolean(String(entry.key ?? entry.apiKey ?? "").trim());
}
