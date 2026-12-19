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
    value: BaseModel
    tokens: int
    model: str


def provider() -> str:
    s = get_settings()
    if s.groq_api_key:
        return "groq"
    return "openai" if s.openai_api_key else "none"


def model_name(vision: bool) -> str:
    s = get_settings()
    return {"groq": s.vision_model if vision else s.text_model, "openai": s.openai_model}.get(provider(), "none")


@lru_cache
def _chat(vision: bool, name: str) -> ChatOpenAI:
    s = get_settings()
    common = {"model": name, "temperature": 0, "max_retries": 0}
    if provider() == "groq":
        reasoning = "none" if name.startswith("qwen/") else "low"
        return ChatOpenAI(**common, api_key=s.groq_api_key, base_url="https://api.groq.com/openai/v1",
                          max_completion_tokens=s.max_output_tokens if vision else s.max_output_tokens + 500,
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
            runnable = _chat(vision, name).with_structured_output(schema, method="json_schema", strict=True,
                                                                  include_raw=True)
            out = runnable.invoke(messages, timeout=remaining)
            break
        except openai.RateLimitError as exc:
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
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
