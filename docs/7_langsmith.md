# Traçabilité avec LangSmith

[LangSmith](https://smith.langchain.com) enregistre le déroulé complet de chaque demande traitée par l'agent LangGraph. On peut ainsi expliquer après coup pourquoi l'assistant a répondu, s'est abstenu ou a proposé un ticket.

Le traçage est **désactivé par défaut**. Sans clé, rien n'est envoyé.

## Ce que montre une trace

Pour chaque question, une trace `medimaint:ask` contient, dans l'ordre :
- les nœuds du graphe : `check_access`, `analyze`, `retrieve`, `consult_history`, `generate`, `verify`, `respond`, `prepare_ticket`, puis la pause d'approbation ;
- la recherche : extraits retrouvés, avec leur document et leur page ;
- chaque appel au modèle : prompt versionné, réponse structurée, tokens, durée ;
- chaque appel MCP (`mcp_call`) : outil, équipement, compte. Le jeton d'approbation y est remplacé par `***`.

La décision humaine (approuver, modifier, rejeter) produit une seconde trace `medimaint:decision:<action>`.

Les deux traces portent la métadonnée `medimaint_run_id`, le même identifiant que la table `runs` (page Supervision) et que les conversations. On peut donc passer d'une ligne de supervision à sa trace détaillée. Les versions des modèles, des prompts, de l'index et du reranker sont jointes à chaque trace.

## Activer

1. Créer un compte sur https://smith.langchain.com, puis une clé dans **Settings > API Keys**.
2. Dans `.env` :
   ```
   LANGSMITH_TRACING=true
   LANGSMITH_API_KEY=<clé>
   LANGSMITH_PROJECT=medimaint
   ```
   **Attention à la région du compte.** Regardez l'adresse du site LangSmith dans le navigateur une fois connecté :
   | Adresse du site | Ligne à ajouter dans `.env` |
   |---|---|
   | `smith.langchain.com` | rien (adresse par défaut) |
   | `eu.smith.langchain.com` | `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com` |
   | `aws.smith.langchain.com` | `LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com` |

   Une clé envoyée à la mauvaise région est refusée avec une erreur **403 Forbidden**, exactement comme une clé fausse. C'est le cas de ce projet : le compte est sur `aws.smith.langchain.com`.
3. Relancer `.\start.ps1`. Le point `/health` et la page Supervision indiquent alors `tracing: langsmith:medimaint`.
4. Poser une question, puis ouvrir le projet `medimaint` dans LangSmith.

Pour filtrer les traces d'une demande précise : **Filter > Metadata > medimaint_run_id = <identifiant>**.

## Confidentialité

Activé, le traçage envoie à LangSmith les questions, les extraits, les réponses et les photos jointes aux prompts. Avec les données de démonstration (fictives et publiques), c'est sans conséquence. En usage réel :
- `LANGSMITH_HIDE_CONTENT=true` n'envoie plus que la structure, les durées, les tokens et les métadonnées, sans aucun contenu ;
- ou utiliser une instance LangSmith auto-hébergée (`LANGSMITH_ENDPOINT`).

Les secrets ne sont jamais tracés : clés dans les variables d'environnement, jetons d'accès dans les en-têtes HTTP, jeton d'approbation masqué.

## Complément : MLflow

LangSmith trace chaque demande en production. MLflow (`mlflow.db`) conserve les expériences hors ligne : entraînement du reranker et campagnes d'évaluation.
