"""Client MCP : transmet l'identité signée de l'utilisateur à chaque appel."""
from __future__ import annotations

import asyncio
import json

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from medimaint.config import get_settings
from medimaint.security import Principal, issue_access_token

ALLOWED_TOOLS = {"get_equipment_history", "get_open_tickets", "create_ticket"}


class MCPError(RuntimeError):
    """Refus explicite du serveur."""


class MCPUnavailable(RuntimeError):
    """Serveur injoignable."""


async def _call(tool: str, arguments: dict, token: str, timeout: float):
    async with streamablehttp_client(get_settings().mcp_url, headers={"Authorization": f"Bearer {token}"},
                                     timeout=timeout) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            return await client.call_tool(tool, arguments)


def call_tool(tool: str, arguments: dict, principal: Principal, timeout: float = 15):
    if tool not in ALLOWED_TOOLS:
        raise MCPError("Outil MCP non autorisé.")
    token = issue_access_token(principal, minutes=2)
    try:
        result = asyncio.run(asyncio.wait_for(_call(tool, arguments, token, timeout), timeout))
    except Exception as exc:
        raise MCPUnavailable("Le service MCP de maintenance est injoignable.") from exc
    text = "\n".join(getattr(b, "text", "") for b in result.content)
    if result.isError:
        raise MCPError(text.split(": ", 1)[-1] or "Appel refusé.")
    if result.structuredContent is not None:
        return result.structuredContent.get("result", result.structuredContent)
    return json.loads(text) if text else []
