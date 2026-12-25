"""Retour à la version précédente. Usage : uv run python -m scripts.rollback index|reranker (API arrêtée)"""
# Script de secours : si un nouvel index ou un nouveau reranker donne de moins bons résultats,
# on revient à la version précédente en une commande (l'ancienne version n'a jamais été supprimée).
# « API arrêtée » : en mode Qdrant embarqué, l'API garde l'index ouvert ; il faut donc l'arrêter avant.
from __future__ import annotations

import json
import sys

from medimaint.config import get_settings


# Réactive le reranker précédent ; s'il n'y en a pas, supprime le pointeur pour revenir au modèle d'origine.
def rollback_reranker() -> str:
    pointer = get_settings().models_dir / "reranker_active.json"
    data = json.loads(pointer.read_text()) if pointer.exists() else {}
    if data.get("previous"):
        pointer.write_text(json.dumps({"active": data["previous"], "previous": data["active"]}))
        return data["previous"]
    pointer.unlink(missing_ok=True)
    return get_settings().reranker_base


# sys.argv : arguments de la ligne de commande ; sys.argv[1:] les donne sans le nom du script.
if __name__ == "__main__":
    if sys.argv[1:] == ["index"]:
        from medimaint.rag import index
        print("Index actif :", index.rollback())
    elif sys.argv[1:] == ["reranker"]:
        print("Reranker actif :", rollback_reranker())
    else:
        raise SystemExit(__doc__)
