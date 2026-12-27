"""Local MCP server, launched by the client as a stdio subprocess."""
import asyncio
import json
import sys

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from services.document_tools import execute, tool_schemas


async def main(path):
    server = Server("legal-documents")

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=tool["function"]["name"],
                           description=tool["function"]["description"],
                           inputSchema=tool["function"]["parameters"])
                for tool in tool_schemas()]

    @server.call_tool()
    async def call_tool(name, arguments):
        result = execute(name, arguments or {}, path)
        return [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
