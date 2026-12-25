"""Client MCP : transmet l'identité signée de l'utilisateur à chaque appel."""
# ============================================================================================
# RÔLE DU FICHIER
# Côté « client » du protocole MCP : c'est l'agent (LangGraph) qui l'utilise pour appeler les outils
# du serveur MCP (historique d'un équipement, tickets ouverts, création de ticket).
#
# MCP EN DEUX MOTS
# MCP (Model Context Protocol) est un protocole standard, créé par Anthropic, pour brancher des « outils »
# sur une application d'IA. Le serveur décrit ses outils (nom, paramètres) ; le client les appelle par HTTP.
# Avantage : n'importe quel client compatible (notre agent, MCP Inspector, un autre assistant) peut utiliser
# les mêmes outils, avec les mêmes contrôles de sécurité côté serveur.
#
# SÉCURITÉ
#   - Liste blanche d'outils (ALLOWED_TOOLS).
#   - Chaque appel transporte l'identité signée de l'utilisateur (jeton JWT de 2 minutes) :
#     le serveur revérifie les droits lui-même, il ne fait pas confiance à l'agent.
# ============================================================================================
from __future__ import annotations

# asyncio : programmation asynchrone ; la bibliothèque MCP est écrite en « async ».
import asyncio
import json

# traceable : décorateur LangSmith qui enregistre chaque appel comme une étape de la trace.
from langsmith import traceable
from mcp import ClientSession

# streamable HTTP : transport MCP standard par requêtes HTTP (alternative au transport « stdio »).
from mcp.client.streamable_http import streamablehttp_client

from medimaint.config import get_settings
from medimaint.security import Principal, issue_access_token

# Liste blanche : même si un texte malveillant demandait un autre outil, le client refuserait de l'appeler.
ALLOWED_TOOLS = {"get_equipment_history", "get_open_tickets", "create_ticket"}


# Deux erreurs distinctes : un REFUS (droits, approbation) n'est pas une PANNE (serveur arrêté) ;
# l'agent ne les présente pas de la même façon à l'utilisateur.
class MCPError(RuntimeError):
    """Refus explicite du serveur."""


class MCPUnavailable(RuntimeError):
    """Serveur injoignable."""


# « async def » : fonction asynchrone (coroutine) ; « await » attend une opération réseau sans bloquer.
async def _call(tool: str, arguments: dict, token: str, timeout: float):
    # Une session MCP courte par appel : connexion HTTP, poignée de main, appel de l'outil, fermeture.
    # Le jeton de l'utilisateur part dans l'en-tête Authorization ; le serveur le vérifie lui-même.
    async with streamablehttp_client(get_settings().mcp_url, headers={"Authorization": f"Bearer {token}"},
                                     timeout=timeout) as (read, write, _):
        async with ClientSession(read, write) as client:
            # initialize() : poignée de main MCP (le client et le serveur s'accordent sur la version du protocole).
            await client.initialize()
            return await client.call_tool(tool, arguments)


def _trace_inputs(inputs: dict) -> dict:
    # Ce qui est envoyé à LangSmith pour un appel MCP : le jeton d'approbation est masqué,
    # et seule l'identité (compte, rôle) de l'utilisateur est conservée.
    arguments = dict(inputs.get("arguments") or {})
    if "approval_token" in arguments:
        arguments["approval_token"] = "***"
    principal = inputs.get("principal")
    return {"tool": inputs.get("tool"), "arguments": arguments,
            "user": getattr(principal, "username", None), "role": getattr(principal, "role", None)}


# Chaque appel MCP apparaît comme une étape « outil » dans la trace LangSmith (sans effet si le traçage est coupé).
@traceable(run_type="tool", name="mcp_call", process_inputs=_trace_inputs)
def call_tool(tool: str, arguments: dict, principal: Principal, timeout: float = 15):
    # Appelle un outil MCP au nom de l'utilisateur et renvoie son résultat décodé.
    if tool not in ALLOWED_TOOLS:
        raise MCPError("Outil MCP non autorisé.")
    # Jeton de 2 minutes seulement : il ne vaut que pour cet appel et ne peut pas être réutilisé longtemps.
    token = issue_access_token(principal, minutes=2)
    try:
        # Le reste de l'application est synchrone : on exécute la coroutine dans sa propre boucle,
        # avec un délai maximal pour ne jamais bloquer l'agent.
        # asyncio.run : lance la coroutine et attend son résultat ; wait_for : l'interrompt si elle dépasse timeout.
        result = asyncio.run(asyncio.wait_for(_call(tool, arguments, token, timeout), timeout))
    except Exception as exc:
        raise MCPUnavailable("Le service MCP de maintenance est injoignable.") from exc
    # Le résultat MCP est une liste de blocs de contenu ; on concatène leurs textes.
    text = "\n".join(getattr(b, "text", "") for b in result.content)
    if result.isError:
        # Refus du serveur (droits, jeton d'approbation invalide...) : on garde seulement le message utile.
        raise MCPError(text.split(": ", 1)[-1] or "Appel refusé.")
    # Les versions récentes de MCP renvoient un contenu structuré ; sinon, le résultat est du JSON en texte.
    if result.structuredContent is not None:
        return result.structuredContent.get("result", result.structuredContent)
    return json.loads(text) if text else []
