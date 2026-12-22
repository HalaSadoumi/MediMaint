"""Prompts versionnés dans Git et chargés comme gabarits LangChain."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import yaml
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate

from medimaint.config import ROOT

# Version active de chaque prompt : changer de version = ajouter prompts/<nom>_v2.yaml et modifier cette ligne.
# Ces versions sont enregistrées avec chaque exécution (traçabilité dans MLflow et la table runs).
ACTIVE = {"answer": "v1", "visual_analysis": "v1", "evidence_check": "v1", "ticket_draft": "v1"}


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    template: ChatPromptTemplate

    def messages(self, images: list[str] | None = None, **values: str) -> list[BaseMessage]:
        """`images` : URL de données base64, ajoutées après le texte utilisateur."""
        messages = self.template.invoke(values).to_messages()
        if images:
            # Le dernier message (celui de l'utilisateur) devient multimodal : texte puis images.
            parts: list = [{"type": "text", "text": messages[-1].content}]
            parts += [{"type": "image_url", "image_url": {"url": url}} for url in images]
            messages[-1] = HumanMessage(content=parts)
        return messages


@lru_cache
def load(name: str) -> Prompt:
    # Lit le fichier YAML (parties system et user) une seule fois par processus.
    version = ACTIVE[name]
    data = yaml.safe_load((ROOT / "prompts" / f"{name}_{version}.yaml").read_text(encoding="utf-8"))
    template = ChatPromptTemplate.from_messages([("system", data["system"]), ("human", data["user"])])
    return Prompt(name, version, template)


def versions() -> dict[str, str]:
    # Exemple : {"prompt_answer": "v1", ...}, enregistré avec chaque exécution.
    return {f"prompt_{k}": v for k, v in ACTIVE.items()}
