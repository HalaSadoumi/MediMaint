"""Accès au modèle : Groq (poids ouverts) en priorité, OpenAI en dépannage."""
# ============================================================================================
# RÔLE DU FICHIER
# Seul point de contact avec le modèle de langage (LLM). Le reste du projet appelle structured(...)
# et ne sait pas quel fournisseur ni quel modèle répond.
#
# CHOIX TECHNIQUES
#   - Groq : héberge des modèles à poids ouverts (Qwen, gpt-oss) sur des puces très rapides ; offre gratuite.
#     Notre PC (CPU, 8 Go) ne pourrait pas faire tourner un modèle de 27 milliards de paramètres.
#   - LangChain (ChatOpenAI) : Groq parle le même « langage » d'API qu'OpenAI ; LangChain fournit le client,
#     la gestion des messages (texte + images) et les sorties structurées (with_structured_output).
#   - Gestion d'erreurs : toute panne (clé absente, quota, réseau, réponse invalide) devient LLMUnavailable.
#     L'agent l'attrape et répond en « mode dégradé » (il montre les passages trouvés sans les rédiger)
#     au lieu de planter.
# ============================================================================================
from __future__ import annotations

# base64 : encode des octets (une image) en texte, pour les envoyer dans un JSON.
import base64
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import TypeVar

# SDK officiel OpenAI : utilisé ici seulement pour reconnaître ses types d'erreurs (RateLimitError...).
import openai
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from medimaint.config import get_settings

# TypeVar : « T » représente n'importe quel schéma Pydantic ; sert à typer structured().
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    """Clé absente, quota atteint, réseau indisponible ou sortie inexploitable."""


@dataclass
# Ce que renvoie structured() : la valeur validée, plus de quoi suivre la consommation.
class LLMResult:
    value: BaseModel        # sortie validée par le schéma Pydantic
    tokens: int             # tokens consommés, pour le suivi du budget
    model: str


def provider() -> str:
    # Groq si sa clé est présente, sinon OpenAI, sinon aucun (l'agent passe alors en mode dégradé).
    s = get_settings()
    if s.groq_api_key:
        return "groq"
    return "openai" if s.openai_api_key else "none"


def model_name(vision: bool) -> str:
    # Avec Groq : modèle multimodal pour les images et la rédaction, modèle texte pour le reste.
    s = get_settings()
    return {"groq": s.vision_model if vision else s.text_model, "openai": s.openai_model}.get(provider(), "none")


# Un client par couple (vision, nom du modèle), créé une seule fois puis réutilisé (lru_cache).
@lru_cache
def _chat(vision: bool, name: str) -> ChatOpenAI:
    # Groq expose une API compatible OpenAI : le même client LangChain sert pour les deux fournisseurs.
    # temperature=0 : réponses aussi reproductibles que possible. max_retries=0 : les nouvelles tentatives
    # sont gérées dans structured(), pour respecter le budget de temps.
    s = get_settings()
    common = {"model": name, "temperature": 0, "max_retries": 0}
    if provider() == "groq":
        # Qwen répond directement (pas de raisonnement caché, plus rapide) ; gpt-oss raisonne un peu.
        reasoning = "none" if name.startswith("qwen/") else "low"
        # base_url : adresse de l'API de Groq, compatible avec celle d'OpenAI.
        return ChatOpenAI(**common, api_key=s.groq_api_key, base_url="https://api.groq.com/openai/v1",
                          # max_completion_tokens : longueur maximale de la réponse (1 token ≈ 3/4 de mot).
                          max_completion_tokens=s.max_output_tokens,
                          reasoning_effort=reasoning, use_responses_api=False)
    return ChatOpenAI(**common, api_key=s.openai_api_key, max_completion_tokens=s.max_output_tokens,
                      use_responses_api=False)


# Paramètres : messages = la conversation à envoyer (système + utilisateur) ; schema = forme attendue ;
# vision = utiliser le modèle multimodal ; timeout = secondes encore disponibles dans le budget de la question.
def structured(messages: list[BaseMessage], schema: type[T], *, vision: bool, timeout: float) -> LLMResult:
    """Appel à sortie contrainte par schéma JSON, puis validation Pydantic."""
    if provider() == "none":
        raise LLMUnavailable("aucune clé GROQ_API_KEY configurée")
    # time.monotonic() : horloge qui ne recule jamais (contrairement à l'heure système), idéale pour les délais.
    name, deadline = model_name(vision), time.monotonic() + timeout
    # Boucle : on ne réessaie qu'en cas de limite de débit (erreur 429), tant que le budget le permet.
    while True:
        remaining = deadline - time.monotonic()
        if remaining < 2:
            raise LLMUnavailable("délai de traitement dépassé")
        try:
            # json_schema + strict=True : le fournisseur contraint la génération au schéma.
            # include_raw=True : on récupère aussi la réponse brute pour compter les tokens.
            runnable = _chat(vision, name).with_structured_output(schema, method="json_schema", strict=True,
                                                                  include_raw=True)
            # invoke : envoie réellement la requête au fournisseur et attend la réponse.
            out = runnable.invoke(messages, timeout=remaining)
            break
        except openai.RateLimitError as exc:
            # Limite de débit : on attend le délai indiqué par le fournisseur, s'il tient dans le budget.
            # « retry-after » : en-tête HTTP par lequel Groq indique combien de secondes attendre avant de réessayer.
            wait = float(exc.response.headers.get("retry-after", 999) or 999)
            if wait + 2 > deadline - time.monotonic():      # attente trop longue : mode dégradé
                raise LLMUnavailable("quota du fournisseur atteint") from exc
            time.sleep(wait)
        # Autres erreurs (réseau, réponse invalide...) : inutile de réessayer, on passe en mode dégradé.
        except (openai.APIError, ValidationError, ValueError) as exc:
            raise LLMUnavailable(f"erreur du modèle ({type(exc).__name__})") from exc
    # out["parsed"] : l'objet Pydantic validé ; None si le modèle n'a pas respecté le schéma.
    if out["parsed"] is None:
        raise LLMUnavailable("sortie du modèle non conforme au schéma")
    # usage_metadata : nombre de tokens consommés, fourni par LangChain (affiché dans la Supervision).
    usage = getattr(out["raw"], "usage_metadata", None) or {}
    return LLMResult(out["parsed"], usage.get("total_tokens", 0), name)


def data_url(jpeg: bytes) -> str:
    # Image encodée en base64 dans une URL « data: », format attendu par les API multimodales.
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
