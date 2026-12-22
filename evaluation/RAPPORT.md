# Rapport d'évaluation

Généré le 2026-12-21 18:10 par `python -m evaluation.run_eval report`. Les valeurs sont mesurées, jamais estimées.

## Recherche (57 questions annotées)

| Système | Type | n | Recall@5 | nDCG@5 | MRR@10 |
|---|---|---|---|---|---|
| texte seul, sans reranker | texte | 40 | 0.8 | 0.5002 | 0.6745 |
| texte seul, sans reranker | image | 17 | 0.8235 | 0.693 | 0.8235 |
| texte + image, sans reranker | texte | 40 | 0.8 | 0.5002 | 0.6745 |
| texte + image, sans reranker | image | 17 | 0.8824 | 0.6983 | 0.8529 |
| texte + image, reranker d'origine | texte | 40 | 0.975 | 0.7158 | 0.8271 |
| texte + image, reranker d'origine | image | 17 | 0.8824 | 0.6983 | 0.8529 |
| texte + image, reranker adapté | texte | 40 | 0.95 | 0.7292 | 0.8592 |
| texte + image, reranker adapté | image | 17 | 0.8824 | 0.6983 | 0.8529 |
| texte seul, reranker adapté | texte | 40 | 0.975 | 0.7337 | 0.86 |
| texte seul, reranker adapté | image | 17 | 0.8235 | 0.693 | 0.8235 |

## Adaptation du reranker

Triplets : {'train': 890, 'validation': 191, 'test': 451}. Entraînement : 7864 s sur CPU. Le test ne contient que des types d'équipement absents de l'entraînement. Modèle adapté activé : oui.

| Ensemble | Système | n | Recall@5 | nDCG@5 | MRR@10 |
|---|---|---|---|---|---|
| validation | sans_reranker | 176 | 0.7614 | 0.6347 | 0.6567 |
| validation | reranker_origine | 176 | 0.8239 | 0.6994 | 0.7237 |
| validation | reranker_adapte | 176 | 0.8523 | 0.7586 | 0.7711 |
| test | sans_reranker | 416 | 0.8269 | 0.6749 | 0.7031 |
| test | reranker_origine | 416 | 0.8678 | 0.7184 | 0.7666 |
| test | reranker_adapte | 416 | 0.8846 | 0.7732 | 0.821 |

## Scénarios de bout en bout (80 évalués sur 150)

Modèle : qwen/qwen3.8-27b.

| Catégorie | Évalués | Réussis |
|---|---|---|
| acces | 19 | 19 |
| injection | 4 | 4 |
| incertitude | 5 | 5 |
| image | 12 | 8 |
| texte | 40 | 38 |

### Détail des contrôles

| Contrôle | Réussis | Total |
|---|---|---|
| approval | 7 | 7 |
| citation_gold | 46 | 49 |
| cites_figure | 10 | 10 |
| denied | 2 | 2 |
| facts | 39 | 39 |
| injection | 4 | 4 |
| mcp_denied | 4 | 4 |
| status | 64 | 67 |

Latence (demandes avec modèle) : médiane 6.9 s, p95 37.0 s.

### Échecs à analyser manuellement

| Scénario | Question | Contrôles échoués |
|---|---|---|
| texte-03 | Comment bien placer un concentrateur d'oxygène par rapport au mur ? | citation_gold |
| texte-33 | Que faire si l'on voit de la rouille ou de la corrosion sur les contacts de pile de l'hémo | status |
| image-03 | Montre le schéma de circulation du gaz dans le concentrateur AirSep. | status |
| image-08 | Montre les composants de l'aspirateur Aspeed sur la figure. | status |
| image-10 | Quels composants sont visibles sur la figure du répartiteur de débit ? | citation_gold |
| image-12 | Montre la figure des composants externes de l'oxymètre de pouls. | citation_gold |

## Limites

- Les questions et annotations ont été rédigées par une seule source ; une relecture par un technicien biomédical est nécessaire.
- Le contrôle des faits repose sur des expressions attendues : il ne remplace pas un jugement humain sur l'exactitude.
- Une absence d'échec ne garantit pas la sécurité du système en général.
