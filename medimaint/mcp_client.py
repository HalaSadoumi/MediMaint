"""Client MCP : transmet l'identité signée de l'utilisateur à chaque appel."""
from __future__ import annotations

import asyncio
import json

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from medimaint.config import get_settings
from medimaint.security import Principal, issue_access_token

# Liste blanche : même si un texte malveillant demandait un autre outil, le client refuserait de l'appeler.
ALLOWED_TOOLS = {"get_equipment_history", "get_open_tickets", "create_ticket"}


class MCPError(RuntimeError):
    """Refus explicite du serveur."""


class MCPUnavailable(RuntimeError):
    """Serveur injoignable."""


async def _call(tool: str, arguments: dict, token: str, timeout: float):
    # Une session MCP courte par appel : connexion HTTP, poignée de main, appel de l'outil, fermeture.
    # Le jeton de l'utilisateur part dans l'en-tête Authorization ; le serveur le vérifie lui-même.
    async with streamablehttp_client(get_settings().mcp_url, headers={"Authorization": f"Bearer {token}"},
                                     timeout=timeout) as (read, write, _):
        async with ClientSession(read, write) as client:
            await client.initialize()
            return await client.call_tool(tool, arguments)


def call_tool(tool: str, arguments: dict, principal: Principal, timeout: float = 15):
    # Appelle un outil MCP au nom de l'utilisateur et renvoie son résultat décodé.
    if tool not in ALLOWED_TOOLS:
        raise MCPError("Outil MCP non autorisé.")
    # Jeton de 2 minutes seulement : il ne vaut que pour cet appel et ne peut pas être réutilisé longtemps.
    token = issue_access_token(principal, minutes=2)
    try:
        # Le reste de l'application est synchrone : on exécute la coroutine dans sa propre boucle,
        # avec un délai maximal pour ne jamais bloquer l'agent.
        result = asyncio.run(asyncio.wait_for(_call(tool, arguments, token, timeout), timeout))
    except Exception as exc:
        raise MCPUnavailable("Le service MCP de maintenance est injoignable.") from exc
    text = "\n".join(getattr(b, "text", "") for b in result.content)
    if result.isError:
        # Refus du serveur (droits, jeton d'approbation invalide...) : on garde seulement le message utile.
        raise MCPError(text.split(": ", 1)[-1] or "Appel refusé.")
    # Les versions récentes de MCP renvoient un contenu structuré ; sinon, le résultat est du JSON en texte.
    if result.structuredContent is not None:
        return result.structuredContent.get("result", result.structuredContent)
    return json.loads(text) if text else []
