import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  isChatGPTSubscriptionOAuth,
  materializeAuthJson,
  symlinkPointsTo,
  materializeModelsJson,
  stripIncompatibleOpenAIBaseUrl,
} from "./auth_materialize.js";

test("ChatGPT OAuth scope is detected", () => {
  assert.equal(
    isChatGPTSubscriptionOAuth({
      type: "oauth",
      access: "tok",
      refresh: "ref",
      scopes: ["openid", "chatgpt.tokens.use.direct"],
    }),
    true,
  );
  assert.equal(isChatGPTSubscriptionOAuth({ type: "api_key", key: "sk" }), false);
});

test("foreign openai baseUrl is stripped for ChatGPT OAuth", () => {
  const providers = {
    openai: { baseUrl: "https://api.apikl.ai/v1" },
    anthropic: { baseUrl: "https://api.apikl.ai" },
  };
  stripIncompatibleOpenAIBaseUrl(providers, {
    openai: {
      type: "oauth",
      access: "tok",
      refresh: "ref",
      scopes: ["chatgpt.tokens.use.direct"],
    },
  });
  assert.equal(providers.openai.baseUrl, undefined);
  assert.equal(providers.anthropic.baseUrl, "https://api.apikl.ai");
});

test("official openai baseUrl is kept for ChatGPT OAuth", () => {
  const providers = { openai: { baseUrl: "https://api.openai.com/v1" } };
  stripIncompatibleOpenAIBaseUrl(providers, {
    openai: { type: "oauth", access: "tok", refresh: "ref", scopes: ["chatgpt.tokens.use.direct"] },
  });
  assert.equal(providers.openai.baseUrl, "https://api.openai.com/v1");
});

function withTempDir(fn: (root: string) => void): void {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "pi-auth-materialize-"));
  try {
    fn(root);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
}

test("materializeAuthJson initializes a 0600 canonical file and symlinks agent auth.json", () => {
  withTempDir((root) => {
    const credentialsDir = path.join(root, "credentials");
    const agentDir = path.join(root, "agent-a");
    const dest = materializeAuthJson(credentialsDir, agentDir);
    const source = path.join(credentialsDir, "pi-auth.json");
    assert.equal(dest, path.join(agentDir, "auth.json"));
    assert.equal(fs.existsSync(source), true);
    assert.equal((fs.statSync(source).mode & 0o777), 0o600);
    assert.equal(fs.readFileSync(source, "utf8"), "{}\n");
    assert.equal(fs.lstatSync(dest).isSymbolicLink(), true);
    assert.equal(fs.realpathSync(dest), fs.realpathSync(source));
    assert.equal(symlinkPointsTo(dest, source), true);
  });
});

test("refresh writes through the agent copy land in the canonical pi-auth.json", () => {
  withTempDir((root) => {
    const credentialsDir = path.join(root, "credentials");
    const source = path.join(credentialsDir, "pi-auth.json");
    fs.mkdirSync(credentialsDir, { recursive: true });
    fs.writeFileSync(
      source,
      `${JSON.stringify({
        openai: { type: "oauth", access: "access-old", refresh: "refresh-old", expires: 1 },
      }, null, 2)}\n`,
      "utf8",
    );
    const dest = materializeAuthJson(credentialsDir, path.join(root, "agent-a"));
    fs.writeFileSync(
      dest,
      `${JSON.stringify({
        openai: { type: "oauth", access: "access-new", refresh: "refresh-new", expires: 99 },
      }, null, 2)}\n`,
      "utf8",
    );
    const canonical = JSON.parse(fs.readFileSync(source, "utf8")) as {
      openai: { access: string; refresh: string; expires: number };
    };
    assert.equal(canonical.openai.access, "access-new");
    assert.equal(canonical.openai.refresh, "refresh-new");
    assert.equal(canonical.openai.expires, 99);
  });
});

test("existing regular agent auth.json is replaced with a symlink to the canonical file", () => {
  withTempDir((root) => {
    const credentialsDir = path.join(root, "credentials");
    const agentDir = path.join(root, "agent-a");
    const source = path.join(credentialsDir, "pi-auth.json");
    const dest = path.join(agentDir, "auth.json");
    fs.mkdirSync(credentialsDir, { recursive: true });
    fs.mkdirSync(agentDir, { recursive: true });
    fs.writeFileSync(
      source,
      `${JSON.stringify({ openai: { type: "api_key", key: "sk-canonical" } }, null, 2)}\n`,
      "utf8",
    );
    fs.writeFileSync(dest, `${JSON.stringify({ openai: { type: "api_key", key: "sk-stale-copy" } }, null, 2)}\n`, "utf8");
    const returned = materializeAuthJson(credentialsDir, agentDir);
    assert.equal(returned, dest);
    assert.equal(fs.lstatSync(dest).isSymbolicLink(), true);
    assert.equal(fs.realpathSync(dest), fs.realpathSync(source));
    const canonical = JSON.parse(fs.readFileSync(source, "utf8")) as { openai: { key: string } };
    assert.equal(canonical.openai.key, "sk-canonical");
  });
});

test("re-materializing an existing correct symlink is a no-op", () => {
  withTempDir((root) => {
    const credentialsDir = path.join(root, "credentials");
    const agentDir = path.join(root, "agent-a");
    const first = materializeAuthJson(credentialsDir, agentDir);
    const inode = fs.lstatSync(first);
    const target = fs.readlinkSync(first);
    materializeAuthJson(credentialsDir, agentDir);
    assert.equal(fs.lstatSync(first).isSymbolicLink(), true);
    assert.equal(fs.readlinkSync(first), target);
    assert.equal(fs.lstatSync(first).mtimeMs, inode.mtimeMs);
  });
});

test("concurrent agent dirs share one realpath so proper-lockfile uses one lock", () => {
  withTempDir((root) => {
    const credentialsDir = path.join(root, "credentials");
    const destA = materializeAuthJson(credentialsDir, path.join(root, "agent-a"));
    const destB = materializeAuthJson(credentialsDir, path.join(root, "agent-b"));
    const source = path.join(credentialsDir, "pi-auth.json");
    assert.equal(fs.realpathSync(destA), fs.realpathSync(source));
    assert.equal(fs.realpathSync(destB), fs.realpathSync(source));
    assert.equal(fs.realpathSync(destA), fs.realpathSync(destB));
    fs.writeFileSync(
      destA,
      `${JSON.stringify({ openai: { type: "api_key", key: "sk-from-a" } }, null, 2)}\n`,
      "utf8",
    );
    const fromB = JSON.parse(fs.readFileSync(destB, "utf8")) as { openai: { key: string } };
    assert.equal(fromB.openai.key, "sk-from-a");
  });
});

test("materializeAuthJson without credentialsDir still creates a local auth.json", () => {
  withTempDir((root) => {
    const agentDir = path.join(root, "agent-local");
    const dest = materializeAuthJson(undefined, agentDir);
    assert.equal(dest, path.join(agentDir, "auth.json"));
    assert.equal(fs.lstatSync(dest).isSymbolicLink(), false);
    assert.equal(fs.readFileSync(dest, "utf8"), "{}\n");
    assert.equal((fs.statSync(dest).mode & 0o777), 0o600);
  });
});

test("custom profile limits are written to models.json", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pi-models-limits-"));
  try {
    const agentDir = path.join(dir, "agent");
    const out = materializeModelsJson(
      {
        profile_id: "LM-Studio-spark-x2.6-4b",
        provider: "LM Studio",
        model_id: "spark-x2.6-4b",
        display_name: "Spark",
        api_type: "openai-completions",
        base_url: "http://127.0.0.1:1234/v1",
        parameters: { max_tokens: 65536, context_window: 128000 },
      },
      agentDir,
    );
    assert.ok(out);
    const written = JSON.parse(fs.readFileSync(out!, "utf8"));
    assert.deepEqual(written.providers["LM Studio"].models, [
      { id: "spark-x2.6-4b", name: "Spark", maxTokens: 65536, contextWindow: 128000 },
    ]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("custom profile without limits leaves Pi defaults", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pi-models-nolimits-"));
  try {
    const out = materializeModelsJson(
      {
        profile_id: "plain",
        provider: "LM Studio",
        model_id: "spark-x2.6-4b",
        api_type: "openai-completions",
        base_url: "http://127.0.0.1:1234/v1",
        parameters: { max_tokens: -1, thinking: "off" },
      },
      path.join(dir, "agent"),
    );
    const written = JSON.parse(fs.readFileSync(out!, "utf8"));
    assert.deepEqual(written.providers["LM Studio"].models, [
      { id: "spark-x2.6-4b", name: "spark-x2.6-4b" },
    ]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
