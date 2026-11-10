import assert from "node:assert/strict";
import test from "node:test";
import {
  isChatGPTSubscriptionOAuth,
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
