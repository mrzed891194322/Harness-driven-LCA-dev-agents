import assert from "node:assert/strict";
import test from "node:test";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { scopedMcp, toolRoutes } from "./tool_groups.js";
import type { SessionLaunchSpec } from "./types.js";

const read = "mcp__schema__read";
const raw = "mcp__harness_control__read";
const routes = { [raw]: read };
function launch(tool_routes: Record<string, string> | undefined) {
  return {
    turn_context: { engine: "lca", tool_routes },
    permission_policy: { allowed_tools: [read] },
    mcp_bindings: { harness_control: {} },
  } as unknown as SessionLaunchSpec;
}

test("old sessions and invalid role routes", () => {
  assert.equal(toolRoutes(launch(undefined)).size, 0);
  for (const bad of [{}, { [raw]: "mcp__schema__edit" }, { "mcp__other__read": read },
    { ...routes, "mcp__harness_control__edit": read }]) {
    assert.throws(() => toolRoutes(launch(bad as Record<string, string>)), /routes?/);
  }
});

test("only granted operations appear on initial connection and reconnect", async () => {
  const offered: string[] = [];
  const pi = { registerTool: ({ name }: { name: string }) => offered.push(name) } as unknown as ExtensionAPI;
  const factory = scopedMcp((api) => {
    for (const name of [raw, "mcp__harness_control__edit", read]) {
      api.registerTool({ name } as Parameters<ExtensionAPI["registerTool"]>[0]);
    }
  }, toolRoutes(launch(routes)));
  await factory(pi);
  await factory(pi);
  assert.deepEqual(offered, [read, read]);
});
