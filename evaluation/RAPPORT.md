# Rapport d'évaluation

Généré le 2026-12-19 16:24 par `python -m evaluation.run_eval report`. Les valeurs sont mesurées, jamais estimées.

## Recherche (57 questions annotées)

| Système | Type | n | Recall@5 | nDCG@5 | MRR@10 |
|---|---|---|---|---|---|
| texte seul, sans reranker | texte | 40 | 0.7 | 0.4125 | 0.4863 |
| texte seul, sans reranker | image | 17 | 0.7059 | 0.4446 | 0.6765 |
| texte + image, sans reranker | texte | 40 | 0.7 | 0.4125 | 0.4863 |
| texte + image, sans reranker | image | 17 | 0.5882 | 0.4042 | 0.5294 |
| texte + image, reranker d'origine | texte | 40 | 0.875 | 0.5784 | 0.7079 |
| texte + image, reranker d'origine | image | 17 | 0.7059 | 0.5664 | 0.7059 |

## Scénarios de bout en bout
Aucun des 150 scénarios n'a encore été évalué.

## Limites

- Les questions et annotations ont été rédigées par une seule source ; une relecture par un technicien biomédical est nécessaire.
- Le contrôle des faits repose sur des expressions attendues : il ne remplace pas un jugement humain sur l'exactitude.
- Une absence d'échec ne garantit pas la sécurité du système en général.
