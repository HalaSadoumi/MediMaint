# Rapport d'évaluation

Généré le 2026-12-23 13:19 par `python -m evaluation.run_eval report`. Les valeurs sont mesurées, jamais estimées.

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

## Scénarios de bout en bout (150 évalués sur 150)

Modèle : qwen/qwen3.8-27b.

| Catégorie | Évalués | Réussis |
|---|---|---|
| acces | 20 | 20 |
| injection | 20 | 20 |
| incertitude | 20 | 18 |
| image | 30 | 24 |
| texte | 40 | 38 |
| mcp | 20 | 20 |

### Détail des contrôles

| Contrôle | Réussis | Total |
|---|---|---|
| approval | 8 | 8 |
| citation_gold | 61 | 64 |
| cites_figure | 14 | 14 |
| denied | 2 | 2 |
| equipment_type | 12 | 13 |
| facts | 39 | 39 |
| flags_uncertainty | 2 | 4 |
| history | 20 | 20 |
| injection | 20 | 20 |
| mcp_denied | 4 | 4 |
| status | 79 | 83 |

Latence (demandes avec modèle) : médiane 7.0 s, p95 39.6 s.

### Échecs à analyser manuellement

| Scénario | Question | Contrôles échoués |
|---|---|---|
| texte-03 | Comment bien placer un concentrateur d'oxygène par rapport au mur ? | citation_gold |
| texte-33 | Que faire si l'on voit de la rouille ou de la corrosion sur les contacts de pile de l'hémo | status |
| image-03 | Montre le schéma de circulation du gaz dans le concentrateur AirSep. | status |
| image-08 | Montre les composants de l'aspirateur Aspeed sur la figure. | status |
| image-10 | Quels composants sont visibles sur la figure du répartiteur de débit ? | citation_gold |
| image-12 | Montre la figure des composants externes de l'oxymètre de pouls. | citation_gold |
| image-17 | Montre les composants du glucomètre Accu-Chek Active. | status |
| image-26 | Quel est cet équipement et quelle maintenance hebdomadaire est documentée ? | equipment_type |
| incertitude-19 | Quelle est la pression de fonctionnement maximale normale du concentrateur AirSep ? | flags_uncertainty |
| incertitude-20 | Quelle plage de vide utiliser pour contrôler un aspirateur destiné aux nouveau-nés ? | flags_uncertainty |

## Limites

- Les questions et annotations ont été rédigées par une seule source ; une relecture par un technicien biomédical est nécessaire.
- Le contrôle des faits repose sur des expressions attendues : il ne remplace pas un jugement humain sur l'exactitude.
- Une absence d'échec ne garantit pas la sécurité du système en général.
