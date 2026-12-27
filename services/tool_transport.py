"""Adapters for the direct Python and MCP transports."""
import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import config
from services.document_tools import execute, tool_schemas, error


class Direct:
    def __init__(self, path):
        self.path = path
        self.schemas = tool_schemas()

    async def call(self, name, arguments):
        return execute(name, arguments, self.path)


class MCP:
    def __init__(self, session, schemas):
        self.session = session
        self.schemas = schemas

    async def call(self, name, arguments):
        try:
            async with asyncio.timeout(20):
                result = await self.session.call_tool(name, arguments)
            if result.isError:
                # MCP SDK rejects invalid schema input before running the handler.
                return error("MCP отклонил вызов: " + " ".join(
                    item.text for item in result.content if item.type == "text")[:1000])
            content = next(item.text for item in result.content if item.type == "text")
            value = json.loads(content)
            return value if isinstance(value, dict) and isinstance(value.get("ok"), bool) else {
                **error("Некорректный ответ MCP."), "transport_error": True}
        except Exception:
            return {**error("Ошибка вызова инструмента через MCP."), "transport_error": True}


@asynccontextmanager
async def transport(mode, path=None):
    path = Path(path or config.DATABASE_PATH).resolve()
    if mode == "direct":
        yield Direct(path)
        return
    if mode != "mcp":
        raise ValueError("Unknown transport")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable,
                                   args=["-m", "services.mcp_server", str(path)],
                                   cwd=str(config.ROOT))
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            async with asyncio.timeout(20):
                await session.initialize()
                tools = (await session.list_tools()).tools
            schemas = [{"type": "function", "function": {"name": tool.name,
                        "description": tool.description, "parameters": tool.inputSchema}}
                       for tool in tools]
            # Use identical tool order as in the direct transport.
            order = {tool["function"]["name"]: i for i, tool in enumerate(tool_schemas())}
            if {tool["function"]["name"] for tool in schemas} != set(order):
                raise RuntimeError("Unexpected MCP tool list")
            schemas.sort(key=lambda tool: order[tool["function"]["name"]])
            yield MCP(session, schemas)
