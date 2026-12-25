# MediMaint AI

Assistant documentaire multimodal et agentique pour la maintenance des équipements médicaux. Il répond en français à partir de vrais manuels techniques, cite la page et la figure utilisées, analyse une photo, consulte des incidents publics par MCP et prépare un ticket qu'un humain doit approuver.

C'est une aide documentaire. Elle ne pilote aucun appareil, ne garantit pas un diagnostic et ne remplace ni les procédures de sécurité ni un technicien habilité.

## Démarrer

Prérequis : Windows, [uv](https://docs.astral.sh/uv/), 8 Go de RAM, une clé gratuite [Groq](https://console.groq.com/keys). Aucun GPU, ni Docker, ni Ollama.

```powershell
cd MediMaint_AI
uv sync                              # dépendances figées par uv.lock
uv run python -m scripts.setup       # secrets, corpus réel, base et index (15 à 30 min la première fois)
# ouvrir .env et renseigner GROQ_API_KEY=...
.\start.ps1                          # MCP + API + interface
```

L'interface s'ouvre sur http://127.0.0.1:8010 (servie par l'API, sans dépendance externe). Trois comptes fictifs partagent le mot de passe `DEMO_PASSWORD` du fichier `.env` :

| Compte | Accès |
|---|---|
| `amina` | équipements respiratoires |
| `karim` | néonatalogie et surveillance |
| `leila` | responsable : tout, plus les corrigés formateurs et la supervision |

Si PowerShell bloque le script : `powershell -ExecutionPolicy Bypass -File .\start.ps1`.

## L'interface

| Page | Contenu |
|---|---|
| Assistant | question, photo glissée ou collée, étapes de l'agent affichées en direct, réponse tamponnée (Sourcé, À préciser, Abstention, Refusé), tiroir des sources, bon de travail à approuver |
| Parc | équipements de votre périmètre, tickets ouverts et incidents FDA comparables |
| Bibliothèque | documents accessibles, lecture page par page, lien vers l'original |
| Journal | vos échanges, chiffrés et effacés après 30 jours |
| Supervision | responsables : latences, issues, versions actives, accès refusés |

## Données : rien n'est inventé

| Donnée | Source | Licence |
|---|---|---|
| 12 modules techniques, 26 aides-mémoire, 7 corrigés | [NEST360](https://nest360.org/resources/) | CC BY-NC-SA 4.0 (modules), CC BY-NC-ND 4.0 (corrigés), non indiquée dans les aides-mémoire |
| Spécifications des concentrateurs d'oxygène, en français | OMS | CC BY-NC-SA 3.0 IGO |
| Rapports d'incident (historique MCP) | [openFDA MAUDE](https://open.fda.gov/apis/device/event/) | domaine public |
| 13 photographies d'appareils | Wikimedia Commons | licences libres, détaillées dans `corpus/sources.json` |

Les PDF et les photos ne sont pas versionnés : `corpus.download` les récupère chez l'éditeur et vérifie l'empreinte SHA-256 des documents. Seuls les comptes, les identifiants d'inventaire (`CONC-AIRSEP`...) et les tickets sont fictifs, comme le prévoit le cahier des charges. Les textes piégés des tests d'injection sont écrits pour ces tests et n'entrent jamais dans le corpus.

## Architecture

```text
Web / Telegram -> FastAPI    (JWT, RBAC, quotas) -> LangGraph
                                                         |-- RAG : Qdrant (texte + images) -> RRF -> reranker
                                                         |-- VLM Qwen 3.8 27B via Groq
                                                         `-- client MCP -> serveur MCP (droits revérifiés)
```

| Dossier | Rôle |
|---|---|
| `medimaint/agent/graph.py` | workflow, budgets, vérification des preuves, pause pour approbation |
| `medimaint/rag/` | extraction et OCR, encodeurs, index versionné, recherche |
| `medimaint/mcp_server.py` | `get_equipment_history`, `get_open_tickets`, `create_ticket` |
| `medimaint/api.py`, `web/` | API et interface web (HTML, CSS, JavaScript sans framework) |
| `prompts/` | prompts versionnés |
| `corpus/`, `training/`, `evaluation/` | sources, adaptation du reranker, 150 scénarios |
| `medimaint/voice.py`, `web/voice.js` | conversation vocale avec l'avatar Maïa ([fonctionnement](docs/8_voix_avatar.md)) |
| `medimaint/telegram.py` | client Telegram facultatif, sans port ouvert ([mise en route](docs/5_telegram.md)) |
| `docs/` | cadrage, fiche de limites, scénario de soutenance, Telegram, [MCP Inspector](docs/6_mcp_inspector.md), [LangSmith](docs/7_langsmith.md), [voix et avatar](docs/8_voix_avatar.md), et le **[guide complet](docs/9_guide_complet.md)** (concepts, choix, rôle de chaque fichier, commandes) |

## Évaluer et adapter

Arrêter l'API avant les commandes marquées (*) : l'index local n'accepte qu'un processus.

```powershell
uv run pytest                                             # tests hors ligne
uv run python -m evaluation.run_eval retrieval            # (*) recherche, sans clé
uv run python -m training.build_triplets                  # (*) triplets du reranker
uv run python -m training.train_reranker                  # (*) adaptation sur CPU
uv run python -m evaluation.run_eval scenarios --limit 20 # bout en bout, services démarrés
uv run mlflow ui --backend-store-uri sqlite:///mlflow.db  # expériences
uv run python -m scripts.rollback index                   # (*) version précédente (ou : reranker)
uv run python -m scripts.mcp_token amina                  # jeton pour tester le serveur MCP avec MCP Inspector
```

Traçabilité : chaque demande peut être tracée dans LangSmith (étapes du graphe, appels au modèle, recherche, appels MCP), reliée à la table `runs` par son identifiant ; voir [docs/7_langsmith.md](docs/7_langsmith.md). Désactivé par défaut.

Les résultats mesurés sont dans [evaluation/RAPPORT.md](evaluation/RAPPORT.md). Le palier gratuit de Groq limite fortement le nombre de requêtes par jour : l'évaluation de bout en bout est reprenable et s'étale sur plusieurs jours.

## Déploiement complet

`docker compose up --build` démarre PostgreSQL, MinIO, Qdrant serveur, le serveur MCP, l'API et l'interface (http://127.0.0.1:8010). Testé de bout en bout sur le PC de 8 Go du projet : la pile occupe environ 2,3 Go dans la machine virtuelle de Docker, dont 1,85 Go pour l'API et ses modèles ; la première question après le démarrage est lente, car la mémoire du PC est saturée. Au quotidien sur 8 Go, `start.ps1` reste plus léger ; 12 Go ou plus sont conseillés pour Docker. Options : `--profile mlops` (MLflow) et `--profile telegram`.

## Problèmes fréquents

| Message | Solution |
|---|---|
| « La synthèse automatique est indisponible » | clé absente ou quota atteint ; les passages trouvés restent consultables |
| « L'index local est déjà ouvert » | arrêter l'API avant la commande |
| « Le service MCP est injoignable » | relancer `start.ps1` |
