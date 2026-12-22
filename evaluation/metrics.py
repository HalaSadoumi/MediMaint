"""Mesures de recherche (pertinence binaire)."""
from __future__ import annotations

import math


def recall_at(ranked: list[str], gold: set[str], k: int) -> float:
    """Au moins un passage attendu dans les k premiers (plusieurs passages peuvent être équivalents)."""
    return float(bool(set(ranked[:k]) & gold))


# Inverse du rang de la première bonne réponse (1 si elle est en tête, 0,5 si elle est 2e...), 0 si absente des k premiers.
def mrr_at(ranked: list[str], gold: set[str], k: int) -> float:
    return next((1 / r for r, uid in enumerate(ranked[:k], 1) if uid in gold), 0.0)


# Gain cumulé actualisé normalisé : une bonne réponse rapporte d'autant plus qu'elle est haut placée.
# On divise par le meilleur score possible pour obtenir une valeur entre 0 et 1.
def ndcg_at(ranked: list[str], gold: set[str], k: int) -> float:
    dcg = sum(1 / math.log2(r + 1) for r, uid in enumerate(ranked[:k], 1) if uid in gold)
    ideal = sum(1 / math.log2(r + 1) for r in range(1, min(len(gold), k) + 1))
    return dcg / ideal if ideal else 0.0


# Moyenne des trois mesures sur toutes les questions, arrondie à 4 décimales.
def summarize(rows: list[tuple[list[str], set[str]]]) -> dict[str, float]:
    n = max(len(rows), 1)
    return {"recall@5": round(sum(recall_at(r, g, 5) for r, g in rows) / n, 4),
            "ndcg@5": round(sum(ndcg_at(r, g, 5) for r, g in rows) / n, 4),
            "mrr@10": round(sum(mrr_at(r, g, 10) for r, g in rows) / n, 4), "n": len(rows)}
