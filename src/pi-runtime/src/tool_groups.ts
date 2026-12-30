import type { ExtensionFactory } from "@earendil-works/pi-coding-agent";
import type { SessionLaunchSpec } from "./types.js";

/** Role-specific, one-to-one MCP names. The original execute closure still calls
 * the bound service, with its own permissions, state and receipt directory. */
export function toolRoutes(spec: SessionLaunchSpec): Map<string, string> {
  const raw = spec.turn_context.engine === "lca" && spec.turn_context.tool_routes;
  if (!raw) return new Map();
  const result = new Map<string, string>();
  const remaining = new Set(spec.permission_policy.allowed_tools);
  for (const [key, value] of Object.entries(raw)) {
    const server = /^mcp__(.+?)__.+$/.exec(key)?.[1];
    if (!server || !Object.hasOwn(spec.mcp_bindings, server) ||
        typeof value !== "string" || !/^mcp__[\w-]+__[\w-]+$/.test(value) || !remaining.delete(value)) {
      throw new Error("Invalid or duplicate MCP tool route.");
    }
    result.set(key, value);
  }
  if (remaining.size) throw new Error("Incomplete MCP tool routes.");
  return result;
}

export function scopedMcp(factory: ExtensionFactory, routes: Map<string, string>): ExtensionFactory {
  if (!routes.size) return factory;
  return (pi) => factory({
    ...pi,
    registerTool(definition) {
      // Unbound operations, including tools newly offered on reconnect, stay hidden.
      const name = routes.get(definition.name);
      if (name) pi.registerTool({ ...definition, name, label: name });
    },
  });
}
