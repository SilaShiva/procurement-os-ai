"""MCP client: real SDK handshake, tool discovery and invocation over stdio.

Each server session lives in its own asyncio task (anyio cancel-scope
affinity: a ClientSession must be entered/exited inside one task). Readiness
is signalled on a dedicated per-server event; requests flow through a
per-server queue so the worker task can never consume its own signal.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@dataclass
class ToolCallResult:
    tool: str
    ok: bool
    data: dict | None
    error: str | None


class MCPClientPool:
    """Starts one MCP subprocess per named server; env passes MCP_SERVER_NAME."""

    def __init__(self, servers: dict[str, str], env: dict[str, str] | None = None):
        self._server_cmds = servers
        self._env = env or {}
        self._queues: dict[str, asyncio.Queue] = {}
        self._ready: dict[str, asyncio.Event] = {}
        self._tasks: list[asyncio.Task] = []
        self._tools: dict[str, list] = {}

    async def start(self, ready_timeout_s: float = 30.0) -> None:
        for name, module in self._server_cmds.items():
            queue: asyncio.Queue = asyncio.Queue()
            ready = asyncio.Event()
            self._queues[name] = queue
            self._ready[name] = ready

            async def _run(name=name, module=module, queue=queue, ready=ready):
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", module],
                    cwd=os.environ.get("PROCUREMENT_REPO_ROOT", os.getcwd()),
                    env={**os.environ, **self._env, "MCP_SERVER_NAME": name},
                )
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        listing = await session.list_tools()
                        self._tools[name] = [
                            {"name": t.name, "description": t.description}
                            for t in listing.tools
                        ]
                        ready.set()
                        while True:
                            kind, payload, fut = await queue.get()
                            if kind == "stop" or fut is None:
                                return
                            try:
                                res = await session.call_tool(payload["tool"], payload["args"])
                                text = res.content[0].text if res.content else "{}"
                                fut.set_result(ToolCallResult(
                                    tool=payload["tool"], ok=not res.is_error,
                                    data=json.loads(text), error=None))
                            except Exception as exc:  # noqa: BLE001
                                if not fut.done():
                                    fut.set_result(ToolCallResult(
                                        tool=payload["tool"], ok=False, data=None,
                                        error=str(exc)))

            self._tasks.append(asyncio.create_task(_run()))
            try:
                await asyncio.wait_for(ready.wait(), timeout=ready_timeout_s)
            except asyncio.TimeoutError:
                raise RuntimeError(f"MCP server {name} failed to start within "
                                   f"{ready_timeout_s}s") from None

    async def list_tools(self, name: str) -> list[dict]:
        return self._tools.get(name, [])

    async def call_tool(self, server: str, tool: str, args: dict,
                        timeout_s: float = 30.0) -> ToolCallResult:
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        await self._queues[server].put(("call", {"tool": tool, "args": args}, fut))
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            return ToolCallResult(tool=tool, ok=False, data=None, error="timeout")

    async def stop(self) -> None:
        for queue in self._queues.values():
            await queue.put(("stop", None, None))
        for t in self._tasks:
            try:
                await asyncio.wait_for(asyncio.shield(t), timeout=5)
            except Exception:
                t.cancel()
