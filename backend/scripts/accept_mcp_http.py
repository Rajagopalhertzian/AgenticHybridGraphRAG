"""Live MCP Streamable HTTP acceptance checks.

Required environment:
  MCP_HTTP_URL (default http://localhost:8001/mcp)
  MCP_TEST_TOKEN (workspace-scoped MCP JWT)
  MCP_TEST_DOCUMENT_ID (readable indexed document in that token's workspace)
"""
import asyncio
import os
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


MCP_URL = os.getenv("MCP_HTTP_URL", "http://localhost:8001/mcp").rstrip("/")
TOKEN = os.getenv("MCP_TEST_TOKEN", "").strip()
DOCUMENT_ID = os.getenv("MCP_TEST_DOCUMENT_ID", "").strip()


async def call_metadata(headers: dict[str, str] | None):
    async with streamable_http_client(MCP_URL, headers=headers or {}) as streams:
        read_stream, write_stream, _ = streams
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            expected = {
                "ask_knowledge_base",
                "retrieve_evidence",
                "get_document_metadata",
                "get_document_excerpt",
            }
            if not expected.issubset(names):
                raise AssertionError(f"MCP tool discovery missing tools: {expected - names}")
            return await session.call_tool(
                "get_document_metadata", {"document_id": DOCUMENT_ID}
            )


async def main() -> int:
    if not TOKEN or not DOCUMENT_ID:
        print("Set MCP_TEST_TOKEN and MCP_TEST_DOCUMENT_ID before running.", file=sys.stderr)
        return 2

    # Authorization is enforced at tool execution; protocol initialization and
    # tool discovery may remain available to unauthenticated MCP clients.
    unauthenticated = await call_metadata(None)
    if not unauthenticated.isError:
        raise AssertionError("Unauthenticated MCP tool invocation unexpectedly succeeded.")
    print("PASS: unauthenticated tool invocation rejected")

    authenticated = await call_metadata({"Authorization": f"Bearer {TOKEN}"})
    if authenticated.isError:
        details = " ".join(
            getattr(item, "text", "") for item in authenticated.content
        )
        raise AssertionError(f"Authenticated metadata call failed: {details}")
    print("PASS: authenticated metadata tool invocation succeeded")
    print("PASS: MCP Streamable HTTP initialize, discovery, and tool-call round trip")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
