"""Analyse déterministe de la question : équipement, marque, demande de figure."""
from __future__ import annotations

import re
import unicodedata

from corpus.equipment import TYPES

_FIGURE = re.compile(r"\b(montre|affiche|figure|schema|photo|illustration|ou se trouve|visibles?|composants? "
                     r"(internes?|externes?))")
_COMPLEMENT = r"(?: (?:d'oxygene|de debit|de pouls|de mucosites|radiantes?|continus?|de temperature|a bulles))*"


def fold(text: str) -> str:
    """Minuscules sans accent, un caractère pour un caractère (les positions sont conservées)."""
    return "".join("'" if c == "’" else unicodedata.normalize("NFKD", c)[0] for c in text).lower()


def detect_types(question: str) -> list[str]:
    """Types d'équipement nommés, dans l'ordre d'apparition."""
    q, found = fold(question), []
    for t in TYPES.values():
        starts = [m.start() for a in t.aliases for m in re.finditer(rf"\b(?:{a})\b", q)]
        if starts:
            found.append((min(starts), t.id))
    return [t for _, t in sorted(found)]


def detect_brand(text: str, equipment_type: str) -> str | None:
    q = fold(text).replace("-", " ")
    return next((b for b in TYPES[equipment_type].brands if fold(b).replace("-", " ") in q), None)


def strip_equipment(question: str, equipment_type: str) -> str:
    """Retire le nom de l'équipement, déjà traité par le filtre : seul le symptôme doit guider la recherche."""
    for alias in TYPES[equipment_type].aliases:
        q = fold(question)
        for m in reversed(list(re.finditer(rf"\b(?:{alias})\b{_COMPLEMENT}", q))):
            question = question[:m.start()] + "appareil" + question[m.end():]
    return question


def wants_figure(question: str) -> bool:
    return bool(_FIGURE.search(fold(question)))
