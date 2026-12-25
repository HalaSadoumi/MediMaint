"""Prompts versionnés dans Git et chargés comme gabarits LangChain."""
# ============================================================================================
# RÔLE DU FICHIER
# Charge les « prompts » (instructions données au modèle) depuis le dossier prompts/.
#
# POURQUOI DES PROMPTS DANS DES FICHIERS YAML VERSIONNÉS ?
#   - On peut améliorer un prompt sans toucher au code Python.
#   - Chaque version est conservée dans Git (answer_v1.yaml, answer_v2.yaml...) : on sait exactement
#     quel texte a produit quelle réponse, et on peut comparer deux versions à l'évaluation.
#   - La version utilisée est enregistrée avec chaque exécution (traçabilité, exigence du cahier des charges).
# Chaque fichier contient deux parties : « system » (le rôle et les règles du modèle) et « user »
# (le gabarit de la demande, avec des emplacements {question}, {evidence}... remplis à l'exécution).
# ============================================================================================
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

# yaml.safe_load : lit le YAML sans jamais exécuter de code contenu dans le fichier (contrairement à yaml.load).
import yaml
from langchain_core.messages import BaseMessage, HumanMessage

# ChatPromptTemplate : gabarit LangChain ; remplace {nom} par les valeurs fournies et produit les messages.
from langchain_core.prompts import ChatPromptTemplate

from medimaint.config import ROOT

# Version active de chaque prompt : changer de version = ajouter prompts/<nom>_v2.yaml et modifier cette ligne.
# Ces versions sont enregistrées avec chaque exécution (traçabilité dans MLflow et la table runs).
ACTIVE = {"answer": "v2", "visual_analysis": "v1", "evidence_check": "v1", "ticket_draft": "v1"}


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    template: ChatPromptTemplate

    # Exemple : load("answer").messages(question="...", evidence="...") -> [message système, message utilisateur].
    def messages(self, images: list[str] | None = None, **values: str) -> list[BaseMessage]:
        """`images` : URL de données base64, ajoutées après le texte utilisateur."""
        # template.invoke(values) remplit les emplacements {…} ; to_messages() donne la liste de messages LangChain.
        messages = self.template.invoke(values).to_messages()
        if images:
            # Le dernier message (celui de l'utilisateur) devient multimodal : texte puis images.
            parts: list = [{"type": "text", "text": messages[-1].content}]
            # Format standard des API multimodales : une liste de « parts », de type texte ou image_url.
            parts += [{"type": "image_url", "image_url": {"url": url}} for url in images]
            messages[-1] = HumanMessage(content=parts)
        return messages


@lru_cache
def load(name: str) -> Prompt:
    # Lit le fichier YAML (parties system et user) une seule fois par processus.
    version = ACTIVE[name]
    data = yaml.safe_load((ROOT / "prompts" / f"{name}_{version}.yaml").read_text(encoding="utf-8"))
    # Conversion YAML -> gabarit LangChain : « system » = consignes, « human » = message de l'utilisateur.
    template = ChatPromptTemplate.from_messages([("system", data["system"]), ("human", data["user"])])
    return Prompt(name, version, template)


def versions() -> dict[str, str]:
    # Exemple : {"prompt_answer": "v1", ...}, enregistré avec chaque exécution.
    return {f"prompt_{k}": v for k, v in ACTIVE.items()}
