"""Analyse déterministe de la question : équipement, marque, demande de figure."""
from __future__ import annotations

import re
import unicodedata

from corpus.equipment import TYPES

# Mots qui signalent une demande visuelle (« montre », « où se trouve », « schéma »...), écrits sans accent
# car la question est d'abord passée par fold().
_FIGURE = re.compile(r"\b(montre|affiche|figure|schema|photo|illustration|ou se trouve|visibles?|composants? "
                     r"(internes?|externes?))")
# Compléments qui suivent souvent un nom d'appareil (« concentrateur d'oxygène », « table radiante »...) :
# ils sont retirés avec le nom pour que seul le symptôme reste dans la requête.
_COMPLEMENT = r"(?: (?:d'oxygene|de debit|de pouls|de mucosites|radiantes?|continus?|de temperature|a bulles))*"


def fold(text: str) -> str:
    """Minuscules sans accent, un caractère pour un caractère (les positions sont conservées)."""
    # NFKD décompose « é » en « e » + accent ; on garde le premier caractère. L'apostrophe typographique
    # devient une apostrophe simple. Même longueur : une position trouvée ici vaut dans le texte d'origine.
    return "".join("'" if c == "’" else unicodedata.normalize("NFKD", c)[0] for c in text).lower()


def detect_types(question: str) -> list[str]:
    """Types d'équipement nommés, dans l'ordre d'apparition."""
    q, found = fold(question), []
    for t in TYPES.values():
        # Position de la première mention de l'un des synonymes de ce type (FR ou EN).
        starts = [m.start() for a in t.aliases for m in re.finditer(rf"\b(?:{a})\b", q)]
        if starts:
            found.append((min(starts), t.id))
    return [t for _, t in sorted(found)]


def detect_brand(text: str, equipment_type: str) -> str | None:
    # Cherche une marque connue pour ce type (ex. « AirSep »), sans tenir compte des tirets ni des accents.
    q = fold(text).replace("-", " ")
    return next((b for b in TYPES[equipment_type].brands if fold(b).replace("-", " ") in q), None)


def strip_equipment(question: str, equipment_type: str) -> str:
    """Retire le nom de l'équipement, déjà traité par le filtre : seul le symptôme doit guider la recherche."""
    for alias in TYPES[equipment_type].aliases:
        q = fold(question)
        # Parcours à l'envers : remplacer depuis la fin ne décale pas les positions encore à traiter.
        for m in reversed(list(re.finditer(rf"\b(?:{alias})\b{_COMPLEMENT}", q))):
            question = question[:m.start()] + "appareil" + question[m.end():]
    return question


def wants_figure(question: str) -> bool:
    # Vrai si l'utilisateur demande à voir une figure, un schéma ou l'emplacement d'une pièce.
    return bool(_FIGURE.search(fold(question)))
