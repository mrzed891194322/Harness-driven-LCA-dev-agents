"""Standalone, offline MCP example for authoring a personal LCA node."""
from mcp.server import MCPServer

server = MCPServer("mass_units")


@server.tool(description="Convert a finite mass in grams to kilograms. Preserve the raw measurement separately.")
def grams_to_kg(grams: float) -> float:
    return grams / 1000


if __name__ == "__main__":
    server.run()
