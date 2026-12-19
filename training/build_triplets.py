"""Triplets du reranker, dérivés des documents réels.

- requête : titre ou symptôme publié dans le manuel (anglais), et sa traduction (training/titres_fr.json) ;
- passage positif : la section correspondante, mot pour mot ;
- négatif difficile : le passage le plus proche selon l'index texte qui ne répond pas à la requête, en
  priorité le MÊME symptôme sur un AUTRE équipement.
Séparation par type d'équipement : aucun document n'est partagé entre entraînement, validation et test.

Usage : uv run python -m training.build_triplets   (API arrêtée)
"""
from __future__ import annotations

import json
import random
import re
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from corpus.equipment import TYPES
from medimaint.db import Element, session
from medimaint.rag import encoders, index
from medimaint.rag.query import strip_equipment
from medimaint.rag.retriever import passage_text

HERE = Path(__file__).resolve().parent
SPLITS = {"validation": {"flow_splitter", "haemoglobinometer"},
          "test": {"suction_pump", "pulse_oximeter", "radiant_warmer"}}
ALL_GROUPS = ("respiratoire", "neonatalogie", "responsables")
TEMPLATES = ("{t}, {e}", "{e} : {t}", "{t} ({e}) ?")


def short_title(title: str) -> str:
    return re.sub(r"^\d+\.? ", "", title.split(" > ")[-1]).strip().lower()


def split_of(equipment_type: str) -> str:
    return next((name for name, types in SPLITS.items() if equipment_type in types), "train")


def main() -> None:
    rng = random.Random(7)
    french = json.loads((HERE / "titres_fr.json").read_text(encoding="utf-8"))
    meaning = {title: variants[0] for title, variants in french.items()}       # titres anglais synonymes
    with session() as db:
        rows = [e for e in db.scalars(select(Element).where(Element.kind == "section").order_by(Element.uid))
                if e.document_id.startswith(("module_", "aide_")) and len(e.text) >= 60]
    by_uid = {e.uid: e for e in rows}
    triplets, seen = [], set()
    for e in rows:
        title = short_title(e.title)
        if title not in french or not e.element_id.endswith(tuple("0123456789")):
            continue
        equivalents = [n.uid for n in rows if n.equipment_type == e.equipment_type and n.brand in (None, e.brand)
                       and meaning.get(short_title(n.title)) == meaning[title]]
        name = TYPES[e.equipment_type].name.lower() + (f" {e.brand}" if e.brand else "")
        queries = [(rng.choice(TEMPLATES).format(t=v, e=name), "fr") for v in french[title]]
        queries.append((f"{title} ({e.equipment_type.replace('_', ' ')}{' ' + e.brand if e.brand else ''})", "en"))
        for n, (query, language) in enumerate(queries):
            # Comme en production : équipement connu -> nom retiré (filtre) ; inconnu -> nom conservé.
            named = (len(triplets) + n) % 2 == 0
            if not named:
                query = strip_equipment(query, e.equipment_type) if language == "fr" else title
            hits = index.search("text", encoders.embed_query(query), ALL_GROUPS,
                                None if named else e.equipment_type, None, 40, figure=False)
            same, other = [], []
            for uid, _ in hits:
                n_ = by_uid.get(uid)
                if n_ is None or (n_.equipment_type == e.equipment_type
                                  and meaning.get(short_title(n_.title)) == meaning[title]):
                    continue        # hors périmètre, ou réponse également acceptable
                (same if meaning.get(short_title(n_.title)) == meaning[title] else other).append(n_)
            negatives = ([rng.choice(same[:4])] if same else []) + ([rng.choice(other[:3])] if other else [])
            if not negatives or (query, e.uid) in seen:
                continue
            seen.add((query, e.uid))
            negative = negatives[0] if rng.random() < .6 else negatives[-1]
            triplets.append({"split": split_of(e.equipment_type), "language": language, "named": named, "query": query,
                             "equipment_type": e.equipment_type, "brand": e.brand, "positive_uid": e.uid,
                             "negative_uid": negative.uid, "gold_uids": equivalents,
                             "positive": passage_text(e, named), "negative": passage_text(negative, named)})
    path = HERE / "triplets.jsonl"
    path.write_text("\n".join(json.dumps(t, ensure_ascii=False) for t in triplets) + "\n", encoding="utf-8")
    print(len(triplets), "triplets", Counter(t["split"] for t in triplets), Counter(t["language"] for t in triplets))


if __name__ == "__main__":
    main()
