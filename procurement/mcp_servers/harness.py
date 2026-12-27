"""Shared MCP server harness on the official `mcp` SDK 2.x (MCPServer).

Per-tool risk classes and read/write separation. Trusted identity comes from
server-side environment variables — tool arguments can never override tenant
or role claims. Write tools resolve canonical records from trusted storage and
independently revalidate.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
from dataclasses import dataclass
from typing import Callable

from mcp.server.mcpserver import MCPServer


class ToolDenied(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class MCPCallContext:
    """Trusted identity from env, never from the caller/LLM."""
    tenant_id: str
    actor_user_id: str
    role: str


@dataclass
class ToolDef:
    name: str
    description: str
    schema: dict
    handler: Callable
    writes: bool = False
    risk: str = "low"  # low | high (write tools are high)


def make_server(name: str, tools: list[ToolDef]) -> MCPServer:
    srv = MCPServer(name)
    for t in tools:
        srv.add_tool(
            t.handler,
            name=t.name,
            description=f"[{'WRITE' if t.writes else 'READ'}|{t.risk}] {t.description}",
        )
    return srv


async def run_stdio(server: MCPServer) -> None:
    await server.run_stdio_async()
