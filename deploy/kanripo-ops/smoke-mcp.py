#!/usr/bin/env python3
"""Smoke-test an MCP snapshot server: initialize, list tools, search a
phrase from a text recovered in the 2026-12-23 mirror re-sync."""
import sys
import anyio
from mcp import ClientSession
try:
    from mcp.client.streamable_http import streamablehttp_client
except ImportError:  # mcp >= 2 renamed the client
    from mcp.client.streamable_http import streamable_http_client as streamablehttp_client

def text_of(result):
    if isinstance(result, tuple):
        result = result[0]
    return getattr(result.content[0], 'text', str(result.content[0]))

async def main():
    url = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:5011/mcp'
    async with streamablehttp_client(url) as streams:
        r, w = streams[0], streams[1]
        async with ClientSession(r, w) as s:
            info = await s.initialize()
            si = getattr(info, 'server_info', None) or getattr(info, 'serverInfo')
            print('server:', si.name, si.version)
            tools = await s.list_tools()
            print('tools:', sorted(t.name for t in tools.tools))
            hit = text_of(await s.call_tool('search_passages', {'query': '受經於嘉興'}))
            print('search finds KR1a0030:', 'KR1a0030' in hit)
            print(hit[:200].replace('\n', ' '))
            cat = text_of(await s.call_tool('browse_catalog', {'kind': 'work', 'query': '周易古占法'}))
            print('catalog:', cat[:200].replace('\n', ' '))

anyio.run(main)
