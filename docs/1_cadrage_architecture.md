# Cadrage et architecture

## Objectif et périmètre

| Élément | Périmètre retenu |
|---|---|
| Utilisateurs | techniciens biomédicaux et responsables de maintenance |
| Corpus | 46 documents réels, 12 types d'équipements en deux familles |
| Famille 1 | oxygénothérapie et assistance respiratoire : concentrateur, bouteille, répartiteur, CPAP à bulles, aspirateur |
| Famille 2 | néonatalogie et surveillance : oxymètre, moniteur de température, bilirubinomètre, glucomètre, hémoglobinomètre, photothérapie, table chauffante |
| Entrées | question en français, photographie, PDF du corpus |
| Sorties | réponse citée, clarification, abstention, brouillon de ticket |
| Hors périmètre | pilotage d'appareil, diagnostic garanti, décision clinique, neutralisation d'une sécurité |

## Écarts assumés par rapport aux choix proposés

| Proposé | Retenu | Raison |
|---|---|---|
| Qwen2.5-VL-7B en local | Qwen 3.8 27B, à poids ouverts, via l'API Groq | pas de GPU et 8 Go de RAM |
| BGE-M3 | multilingual-e5-small | BGE-M3 pèse 2,3 Go |
| PostgreSQL, MinIO, Qdrant serveur | SQLite, fichiers, Qdrant embarqué par défaut | même code ; les services sont activés par Docker Compose |
| GPU de 24 Go | aucun | l'inférence est distante |
| Streamlit | interface web sur mesure servie par FastAPI | progression réelle des étapes de l'agent (flux SSE), tiroir des sources, aucune dépendance externe ; une seule origine, protégée par une politique CSP stricte |

Conséquence importante : les questions, photos et extraits sont envoyés à Groq. N'utiliser aucune donnée de patient.

## Workflow

```text
check_access -> analyze -> retrieve -> consult_history (MCP, si demandé) -> generate -> verify -> respond
                                                                              ^            |
                                                                              `- 1 reprise-'
respond -> prepare_ticket (si demandé) -> await_approval [pause durable] -> create_ticket (MCP)
```

- `analyze` : règles pour l'équipement et les demandes à risque ; VLM seulement s'il y a une photo.
- `verify` : les citations doivent viser un élément récupéré, puis un second modèle contrôle que chaque affirmation est soutenue. Une affirmation non soutenue provoque une réécriture, puis une abstention.
- `await_approval` : l'état est conservé sur disque, l'approbation survit à un redémarrage.

## Flux de données

1. Ingestion : PDF -> sections, tableaux, figures (PyMuPDF), OCR local (RapidOCR) -> vecteurs texte et CLIP -> Qdrant. Chaque élément garde document, version, page, identifiant, type d'équipement et groupes d'accès.
2. Recherche : filtre d'accès dans Qdrant -> recherche par langue, recherche des figures et recherche visuelle -> fusion RRF -> reranker -> 5 preuves au plus.
3. Réponse : preuves et une figure au plus -> VLM -> JSON validé par Pydantic -> vérification -> utilisateur.

## Analyse des risques

| Risque | Mesure | Contrôle |
|---|---|---|
| Réponse inventée | citations obligatoires, vérification, abstention | `tests/test_agent.py`, scénarios « texte » |
| Fuite entre groupes | filtre avant recherche, second contrôle en base, contrôle à l'ouverture | `tests/test_security.py`, scénarios « accès » |
| Ticket non approuvé | jeton signé lié à l'utilisateur et au contenu, vérifié par le serveur MCP | scénarios « accès » 13 à 20 |
| Doublon | clé d'idempotence unique en base | `test_ticket_requires_approval_and_is_idempotent` |
| Injection de prompt | données balisées, aucun outil choisi par le modèle, création impossible sans jeton | 20 scénarios « injection » |
| Photo sensible | EXIF supprimé, chiffrement, purge à 30 jours | `test_photo_is_validated_and_stripped_of_exif` |
| Quota du fournisseur | budgets, mode dégradé avec passages | `test_degraded_mode_returns_passages_without_llm` |

Choix clé contre l'injection : le modèle ne décide d'aucun appel d'outil. Le graphe choisit les outils à partir de la question de l'utilisateur ; un texte piégé dans un document ne peut donc pas déclencher d'action.

## Budgets appliqués par le code

3 appels MCP, 6 appels au modèle et 60 s par demande ; photo de 8 Mo réduite à 1024 px ; 5 000 caractères d'extraits ; 60 demandes par utilisateur et par jour. Valeurs dans `medimaint/config.py`.
