"""Launch the demo server through Pulse using the official MCP client."""
import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    server = StdioServerParameters(
        command="mcp-pulse",
        args=["wrap", "--name", "Shipping assistant", "--intent",
              "Find an oak desk and quote shipping to 08830", "--",
              sys.executable, "-m", "demo_agent.server"],
    )
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        await client.list_tools()
        for name, args in [
            ("catalog.search", {"query":"oak desk"}),
            ("stock.lookup", {"sku":"DESK-OAK-42"}),
            ("shipping.quote", {"zip":"08830"}),
        ]:
            print((await client.call_tool(name, args)).content)


if __name__ == "__main__":
    asyncio.run(main())
