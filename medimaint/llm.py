"""Accès au modèle : Groq (poids ouverts) en priorité, OpenAI en dépannage."""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import TypeVar

import openai
from langchain_core.messages import BaseMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from medimaint.config import get_settings

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    """Clé absente, quota atteint, réseau indisponible ou sortie inexploitable."""


@dataclass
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
        return ChatOpenAI(**common, api_key=s.groq_api_key, base_url="https://api.groq.com/openai/v1",
                          max_completion_tokens=s.max_output_tokens,
                          reasoning_effort=reasoning, use_responses_api=False)
    return ChatOpenAI(**common, api_key=s.openai_api_key, max_completion_tokens=s.max_output_tokens,
                      use_responses_api=False)


def structured(messages: list[BaseMessage], schema: type[T], *, vision: bool, timeout: float) -> LLMResult:
    """Appel à sortie contrainte par schéma JSON, puis validation Pydantic."""
    if provider() == "none":
        raise LLMUnavailable("aucune clé GROQ_API_KEY configurée")
    name, deadline = model_name(vision), time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining < 2:
            raise LLMUnavailable("délai de traitement dépassé")
        try:
            # json_schema + strict=True : le fournisseur contraint la génération au schéma.
            # include_raw=True : on récupère aussi la réponse brute pour compter les tokens.
            runnable = _chat(vision, name).with_structured_output(schema, method="json_schema", strict=True,
                                                                  include_raw=True)
            out = runnable.invoke(messages, timeout=remaining)
            break
        except openai.RateLimitError as exc:
            # Limite de débit : on attend le délai indiqué par le fournisseur, s'il tient dans le budget.
            wait = float(exc.response.headers.get("retry-after", 999) or 999)
            if wait + 2 > deadline - time.monotonic():      # attente trop longue : mode dégradé
                raise LLMUnavailable("quota du fournisseur atteint") from exc
            time.sleep(wait)
        except (openai.APIError, ValidationError, ValueError) as exc:
            raise LLMUnavailable(f"erreur du modèle ({type(exc).__name__})") from exc
    if out["parsed"] is None:
        raise LLMUnavailable("sortie du modèle non conforme au schéma")
    usage = getattr(out["raw"], "usage_metadata", None) or {}
    return LLMResult(out["parsed"], usage.get("total_tokens", 0), name)


def data_url(jpeg: bytes) -> str:
    # Image encodée en base64 dans une URL « data: », format attendu par les API multimodales.
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
