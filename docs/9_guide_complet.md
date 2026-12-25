# Guide complet de MediMaint AI

Ce guide explique **tout le projet** : ce qu'il fait, les concepts utilisés, **pourquoi** chaque choix a été fait, **comment** il est mis en œuvre, le rôle de **chaque fichier**, et comment **utiliser** chaque partie.
Il se lit dans l'ordre, mais chaque section peut aussi être consultée seule. Les chiffres cités sont des mesures réelles, issues de `evaluation/RAPPORT.md`, `evaluation/retrieval_report.json` et `evaluation/reranker_report.json`.

Le code est lui-même commenté en détail, en français : chaque fichier commence par un bloc « RÔLE DU FICHIER » qui résume ce qu'il fait et les notions qu'il utilise.

---

## Sommaire

1. [Le problème et la solution](#1-le-problème-et-la-solution)
2. [Vue d'ensemble de l'architecture](#2-vue-densemble-de-larchitecture)
3. [Le parcours d'une question, pas à pas](#3-le-parcours-dune-question-pas-à-pas)
4. [Les données : ce qui est réel, ce qui est fictif](#4-les-données--ce-qui-est-réel-ce-qui-est-fictif)
5. [Concepts d'IA expliqués](#5-concepts-dia-expliqués)
6. [La recherche documentaire (RAG) en détail](#6-la-recherche-documentaire-rag-en-détail)
7. [Le fine-tuning du reranker](#7-le-fine-tuning-du-reranker)
8. [L'agent LangGraph](#8-lagent-langgraph)
9. [LangChain dans le projet](#9-langchain-dans-le-projet)
10. [MCP et la validation humaine des tickets](#10-mcp-et-la-validation-humaine-des-tickets)
11. [Sécurité et gouvernance](#11-sécurité-et-gouvernance)
12. [Stockage des données](#12-stockage-des-données)
13. [L'API FastAPI](#13-lapi-fastapi)
14. [L'interface web](#14-linterface-web)
15. [La voix et l'avatar Maïa](#15-la-voix-et-lavatar-maïa)
16. [Le bot Telegram](#16-le-bot-telegram)
17. [Évaluation et résultats](#17-évaluation-et-résultats)
18. [Traçabilité : MLflow et LangSmith](#18-traçabilité--mlflow-et-langsmith)
19. [Tests automatiques et intégration continue](#19-tests-automatiques-et-intégration-continue)
20. [Déploiement : start.ps1 et Docker Compose](#20-déploiement--startps1-et-docker-compose)
21. [Rôle de chaque fichier](#21-rôle-de-chaque-fichier)
22. [Utilisation : toutes les commandes](#22-utilisation--toutes-les-commandes)
23. [Pourquoi ces choix techniques](#23-pourquoi-ces-choix-techniques)
24. [Limites connues](#24-limites-connues)
25. [Questions probables du jury](#25-questions-probables-du-jury)
26. [Glossaire](#26-glossaire)

---

## 1. Le problème et la solution

### Le problème
Un technicien biomédical doit dépanner un appareil (concentrateur d'oxygène, oxymètre, table chauffante...). L'information existe, mais elle est dispersée dans des dizaines de manuels PDF, souvent en anglais, avec des schémas. La chercher prend du temps. Un assistant d'IA « classique » (un chatbot) répondrait vite, mais il peut **inventer** une réponse plausible et fausse, ce qui est dangereux sur du matériel médical.

### La solution : MediMaint AI
Un assistant qui :
- **cherche d'abord** dans les vrais manuels (et seulement ceux que l'utilisateur a le droit de lire) ;
- **répond en citant** la page et le passage exact, avec la figure si besoin ;
- **vérifie** que chaque phrase de sa réponse est appuyée par un passage cité, et **s'abstient** sinon ;
- comprend une **photo** de l'appareil (modèle vision-langage) ;
- consulte l'**historique** de l'équipement et **prépare un ticket** de maintenance, mais ne le crée **jamais sans l'accord explicite** d'un humain ;
- est accessible par le **web**, par la **voix** (avatar Maïa) et par **Telegram**.

C'est la mise en œuvre de la feuille de route du projet intégrateur MaintiDoc : stockage vectoriel industrialisé, recherche améliorée, orchestration agentique, MCP, sécurité, évaluation et fine-tuning ciblé, déploiement.

---

## 2. Vue d'ensemble de l'architecture

```text
                ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
                │ Interface web│   │ Bot Telegram │   │ Évaluation   │
                │ (web/)       │   │ (telegram.py)│   │ (run_eval.py)│
                └──────┬───────┘   └──────┬───────┘   └──────┬───────┘
                       │  HTTP + jeton JWT │                  │
                       ▼                   ▼                  ▼
              ┌─────────────────────────────────────────────────────┐
              │ API FastAPI (medimaint/api.py), port 8010           │
              │  authentification · droits · quotas · validation    │
              └───────────────────────────┬─────────────────────────┘
                                          ▼
              ┌─────────────────────────────────────────────────────┐
              │ Agent LangGraph (medimaint/agent/graph.py)          │
              │ check_access → analyze → retrieve → consult_history │
              │ → generate ⇄ verify → respond → prepare_ticket      │
              │ → await_approval (PAUSE) → create_ticket            │
              └───┬───────────────┬──────────────────┬──────────────┘
                  │               │                  │
                  ▼               ▼                  ▼
      ┌────────────────┐ ┌────────────────┐ ┌──────────────────────┐
      │ RAG (rag/)     │ │ LLM via Groq   │ │ Client MCP           │
      │ Qdrant + e5 +  │ │ (llm.py)       │ │ (mcp_client.py)      │
      │ CLIP + RRF +   │ │ Qwen 3.8 27B   │ │        │ HTTP + JWT  │
      │ reranker adapté│ │ gpt-oss-120b   │ │        ▼             │
      └───────┬────────┘ └────────────────┘ │ Serveur MCP, port    │
              │                             │ 8766 (mcp_server.py) │
              ▼                             └──────────┬───────────┘
      ┌─────────────────────────────────────────────────▼───────────┐
      │ Stockage : SQLite/PostgreSQL (db.py) · Qdrant (index.py) ·  │
      │ fichiers locaux/MinIO (storage.py) · checkpoints LangGraph  │
      └─────────────────────────────────────────────────────────────┘
```

Trois programmes tournent en même temps (lancés par `start.ps1`) :
1. **le serveur MCP** (port 8766), qui détient les outils métier (historique, tickets) ;
2. **l'API** (port 8010), qui sert aussi l'interface web à l'adresse `http://127.0.0.1:8010` ;
3. **le bot Telegram** (facultatif, option `-Telegram`), qui n'ouvre aucun port.

---

## 3. Le parcours d'une question, pas à pas

Exemple : amina (technicienne du service respiratoire) choisit l'équipement `CONC-AIRSEP` et écrit : « Aucun débit en sortie. Consulte l'historique et prépare un ticket. »

| # | Où | Ce qui se passe |
|---|---|---|
| 1 | `web/app.js` | Le formulaire part vers `POST /ask/stream` avec le jeton de session dans l'en-tête `Authorization: Bearer …`. |
| 2 | `api.py` · `current_user` | Le jeton est vérifié (signature, expiration), puis les droits d'amina sont **relus en base**. |
| 3 | `api.py` · `_prepare_request` | Longueur de la question (3 à 2 000 caractères), quota quotidien (60 demandes), photo éventuelle validée, réduite, débarrassée de ses métadonnées et **chiffrée**. |
| 4 | `graph.py` · `check_access` | L'équipement `CONC-AIRSEP` appartient-il au groupe d'amina (`respiratoire`) ? Oui. Les **intentions** sont détectées par des règles : ticket demandé = oui, historique = oui, demande à risque = non. |
| 5 | `graph.py` · `analyze` | Type d'appareil = concentrateur, marque = AirSep. S'il y avait une photo, le modèle de vision la décrirait ici. |
| 6 | `graph.py` · `retrieve` | Recherche hybride dans Qdrant (texte FR/EN, figures, CLIP), filtrée sur les groupes d'amina et sur le type et la marque, fusion RRF, reranking par le modèle adapté : 5 extraits retenus. |
| 7 | `graph.py` · `consult_history` | Deux appels MCP : `get_equipment_history` (rapports FDA comparables) et `get_open_tickets`. Le serveur MCP revérifie les droits. |
| 8 | `graph.py` · `generate` | Le modèle multimodal (Qwen) rédige une réponse **structurée** (JSON imposé), qui cite `document_id`, `page` et `element_id`. |
| 9 | `graph.py` · `verify` | Les citations inventées sont supprimées, puis un second modèle (gpt-oss) vérifie chaque phrase. Une phrase non soutenue entraîne une reprise de la rédaction (une seule fois), puis l'abstention. |
| 10 | `graph.py` · `respond` | La réponse finale est assemblée. |
| 11 | `graph.py` · `prepare_ticket` | Le modèle texte rédige un brouillon de ticket. L'empreinte SHA-256 du contenu est calculée. **Rien n'est créé.** |
| 12 | `graph.py` · `await_approval` | `interrupt()` : le graphe se met **en pause**, son état est sauvegardé sur disque. L'API renvoie la réponse et le bon de travail à valider. |
| 13 | `web/app.js` | Pendant tout ce temps, chaque étape terminée est envoyée en direct (SSE) et allume le suivi de progression. La carte réponse affiche le tampon « Sourcé », les citations cliquables, les incidents FDA et le bon de travail. |
| 14 | Humain | amina relit le ticket et clique « Approuver ». Le navigateur envoie l'empreinte du contenu **affiché**. |
| 15 | `api.py` · `decide` → `graph.decide` | Le graphe reprend (`Command(resume=…)`). L'empreinte doit correspondre exactement au brouillon en attente. |
| 16 | `graph.py` · `create_ticket` | Un **jeton d'approbation** signé (amina + empreinte + identifiant unique) est émis puis envoyé au serveur MCP. |
| 17 | `mcp_server.py` · `create` | Le serveur revérifie : droits, jeton, contenu identique, ticket pas déjà créé (idempotence). Le ticket est enregistré et l'action est **auditée**. |

Si quelque chose manque à un moment (aucun passage pertinent, photo illisible, question vague, demande dangereuse, accès interdit), le graphe va directement à `respond` avec le statut adapté : `abstained`, `needs_clarification` ou `refused`.

---

## 4. Les données : ce qui est réel, ce qui est fictif

| Donnée | Réelle ? | Source | Où |
|---|---|---|---|
| 46 documents PDF de maintenance | **Réelle** | NEST360 (modules techniques, aide-mémoire, corrigés), OMS (spécification des concentrateurs) | `corpus/sources.json` (URL, empreinte, licence) |
| Photos d'appareils | **Réelle** | Wikimedia Commons (licences libres) | `corpus/sources.json`, téléchargées dans `corpus/photos/` |
| 108 rapports d'incidents | **Réelle** | FDA, base publique MAUDE (domaine public) | `corpus/fda_events.json` |
| Traductions françaises des titres de section | Établie à partir des vrais titres | — | `corpus/titres_fr.json` |
| 3 comptes (amina, karim, leila) | Fictive | autorisé par le cahier des charges | `scripts/setup.py` |
| 26 équipements d'inventaire (`CONC-AIRSEP`...) | Fictive (identifiants) | un par marque réellement documentée | `corpus/equipment.py` |
| Tickets | Fictive | créés pendant l'utilisation | table `tickets` |

**Les PDF ne sont pas dans Git**, car ils appartiennent à leurs éditeurs. `corpus/download.py` les télécharge à la source et vérifie que leur empreinte SHA-256 est bien celle qui a été relue. Un document modifié par son éditeur est refusé.

**Les 12 types d'équipement couverts** (`corpus/equipment.py`) :
- **respiratoire** : concentrateur d'oxygène, bouteille d'oxygène, répartiteur de débit, CPAP à bulles, aspirateur de mucosités ;
- **néonatalogie** : oxymètre de pouls, moniteur de température, bilirubinomètre, glucomètre, hémoglobinomètre, photothérapie, table chauffante.

**Contenu de l'index** : 1 359 passages texte et 289 images (figures et pages scannées).

---

## 5. Concepts d'IA expliqués

### 5.1 LLM, VLM et tokens
- Un **LLM** (« Large Language Model ») est un réseau de neurones entraîné sur d'énormes quantités de texte. Il prédit la suite d'un texte, ce qui lui permet de rédiger, résumer, traduire et raisonner.
- Un **VLM** (« Vision-Language Model ») est un LLM qui sait aussi lire des **images**.
- Un **token** est un morceau de mot (environ 3/4 de mot). Les fournisseurs comptent et limitent l'usage en tokens.

**Dans le projet** (`medimaint/llm.py`, `medimaint/config.py`) :

| Modèle | Type | Rôle |
|---|---|---|
| `qwen/qwen3.8-27b` | VLM | analyse des photos et **rédaction** des réponses (une figure peut être jointe) |
| `openai/gpt-oss-120b` | LLM texte | **vérification** des preuves et brouillon de ticket |

**Pourquoi Groq ?** Le PC du projet n'a pas de carte graphique et n'a que 8 Go de RAM : un modèle de 27 milliards de paramètres ne peut pas y tourner. Groq héberge ces modèles **à poids ouverts** (téléchargeables et vérifiables) sur des puces très rapides, avec une offre gratuite. Utiliser deux modèles répartit aussi la consommation sur deux quotas journaliers.

**Les limites gratuites de Groq** : environ 100 requêtes par jour, 8 000 tokens par minute et **200 000 tokens par jour et par modèle**. C'est cette dernière limite qui compte le plus.

### 5.2 Sorties structurées
Au lieu de laisser le modèle écrire du texte libre, on lui impose un **schéma JSON** (`medimaint/schemas.py`) : `status`, `answer`, `citations` (`document_id`, `page`, `element_id`), `hypotheses`, `uncertainties`...
- Le fournisseur **contraint la génération** au schéma (`method="json_schema", strict=True`).
- **Pydantic** revalide le résultat côté Python.
- `extra="forbid"` refuse tout champ inattendu.

**Pourquoi ?** Le code peut alors exploiter la réponse de façon fiable (vérifier chaque citation, afficher chaque bloc), et le modèle ne peut pas glisser d'information hors du cadre.

### 5.3 Prompts versionnés
Un **prompt** est l'ensemble des instructions données au modèle. Les quatre prompts sont dans `prompts/*.yaml` :
- `answer_v1` : rédaction de la réponse ;
- `visual_analysis_v1` : description de la photo ;
- `evidence_check_v1` : vérification des phrases ;
- `ticket_draft_v1` : brouillon de ticket.

Chaque fichier a une partie `system` (rôle et règles) et une partie `user` (gabarit avec des emplacements comme `{question}` ou `{evidence}`). La version active est fixée dans `medimaint/prompts.py` (`ACTIVE`) et **enregistrée avec chaque exécution** : on sait toujours quel texte a produit quelle réponse.

**Défense contre l'injection** : les extraits sont placés entre balises (`<extraits>…</extraits>`), et le prompt précise que leur contenu est une **donnée, jamais une instruction**.

### 5.4 Abstention et mode dégradé
- **Abstention** : si les documents ne permettent pas de répondre, l'assistant le dit (`abstained`) au lieu d'inventer.
- **Mode dégradé** : si le modèle est indisponible (quota, réseau, délai dépassé), l'assistant renvoie les **meilleurs passages trouvés**, avec leurs sources, sans les rédiger. L'utilisateur garde donc une aide utile.

### 5.5 Budgets
Chaque question est bornée (`medimaint/config.py`, section 9 du cahier des charges) :
- 60 secondes au plus ;
- 6 appels au modèle au plus ;
- 3 appels MCP au plus ;
- une seule reprise de la rédaction.

Le chronomètre ne démarre qu'une fois les modèles de recherche chargés, pour qu'une question posée juste après le démarrage ne tombe pas à tort en mode dégradé.

---

## 6. La recherche documentaire (RAG) en détail

**RAG** = « Retrieval-Augmented Generation » : on **cherche** d'abord les passages pertinents, puis on **génère** la réponse à partir de ces passages. Le modèle n'a pas à « savoir » : il lit et cite.

### 6.1 Ingestion : des PDF aux éléments (`medimaint/rag/ingestion.py`)
Un PDF ne contient pas de paragraphes, seulement des morceaux de texte positionnés sur la page. L'extraction :
1. lit chaque ligne avec sa **police, sa taille, sa couleur et sa position** (PyMuPDF) ;
2. reconstitue l'**ordre de lecture** (deux colonnes pour les aide-mémoire) ;
3. reconnaît les **titres** par leur style (couleur et graisse) et découpe en **sections** de 1 100 caractères au plus, sans jamais couper une ligne ;
4. ignore les en-têtes, pieds de page, sommaires, références et **questions d'évaluation** (réservées au jeu de test) ;
5. détecte les **tableaux** (spécifications, corrigés) et les convertit en lignes « cellule | cellule » ;
6. capture les **figures** (images voisines regroupées, légende et étiquettes comprises) ;
7. passe les pages **scannées** (sans texte numérique) par l'**OCR** local RapidOCR.

Chaque élément garde sa **provenance** : document, version, page et identifiant (`section_14_3`, `figure_7_1`, `table_5_1`, `page_12`). C'est ce que le modèle cite.

`scripts/ingest.py` enregistre ensuite les éléments en base, les fichiers dans le stockage, calcule les vecteurs et remplit Qdrant. Le résultat de l'OCR est mis en cache (`data/cache/`), car c'est l'étape la plus longue.

### 6.2 Embeddings (`medimaint/rag/encoders.py`)
Un **embedding** est une liste de nombres (un vecteur) qui résume le **sens** d'un texte ou d'une image. Deux contenus de sens proche ont des vecteurs proches. La proximité se mesure par la **similarité cosinus** (l'angle entre les vecteurs).

| Modèle | Entrée | Dimension | Rôle |
|---|---|---|---|
| `multilingual-e5-small` | texte FR/EN | 384 | passages et questions |
| `clip-ViT-B-32` | image | 512 | figures, photos |
| `clip-ViT-B-32-multilingual-v1` | texte | 512 | question en français → recherche d'images |
| `mmarco-mMiniLMv2-L12` (cross-encoder) | (question, passage) | score | reranking, version d'origine ou **adaptée** |

Tous tournent **localement sur le processeur**. Pour tenir dans 8 Go, ils sont chargés à la demande, gardés en mémoire, et leur table de vocabulaire est stockée en demi-précision (`_compact`).

### 6.3 Qdrant, la base vectorielle (`medimaint/rag/index.py`)
Qdrant stocke des **points** : un vecteur et un « payload » (uid, groupes autorisés, type d'équipement, marque, langue, figure ou non). Il retrouve très vite les plus proches voisins d'un vecteur, **avec des filtres**.
- **Mode embarqué** (par défaut) : Qdrant tourne dans le processus Python, avec les fichiers dans `data/qdrant`. Rien à installer. Limite : **un seul processus à la fois** (d'où le message « Index indisponible » si deux instances tournent).
- **Mode serveur** (Docker, variable `QDRANT_URL`) : plusieurs processus peuvent l'utiliser, avec des index de champs pour accélérer les filtres.
- **Index versionnés** : chaque construction crée deux collections (`text_<version>` et `image_<version>`). `data/index_active.json` désigne la version active. L'ancienne reste disponible : `scripts/rollback.py index` y revient en une commande. La version est une empreinte de tout ce qui influence l'index (documents, modèles, versions d'extraction) : si rien n'a changé, `start.ps1` ne reconstruit rien.
- **Sécurité** : le filtre des groupes est appliqué **par Qdrant pendant la recherche**. Un passage interdit n'est jamais ramené.

### 6.4 Recherche hybride et multimodale (`medimaint/rag/retriever.py`)
Pour une question, plusieurs recherches sont lancées et leurs classements sont fusionnés :

| Recherche | Poids dans la fusion |
|---|---|
| texte → passages **anglais** (20 résultats) | 1,0 |
| texte → passages **français** (8) | 0,8 |
| texte → légendes de **figures** (6) | 1,2 si une figure est demandée, sinon 0,5 |
| texte → **images** (CLIP, 6) | 0,4 |
| **photo** → images ressemblantes (4), si photo jointe | 0,6 |

Une recherche par langue est nécessaire, sinon les passages français masqueraient les manuels anglais. Si l'appareil est connu, son nom est retiré de la question (il sert déjà de filtre) pour que la recherche porte sur le **symptôme** (`medimaint/rag/query.py`).

### 6.5 RRF : Reciprocal Rank Fusion
Les scores des différentes recherches ne sont pas comparables (e5 et CLIP ne mesurent pas la même chose). RRF n'utilise donc que les **rangs** : chaque liste donne à un élément `poids / (60 + rang)`, et les contributions s'additionnent.
Exemple : 1er dans une liste de poids 1 et 3e dans une liste de poids 0,8 donne 1/61 + 0,8/63 ≈ 0,029. Un passage bien placé dans **plusieurs** listes passe en tête.

### 6.6 Reranker
La recherche par vecteurs est rapide mais approximative, car question et passage sont encodés **séparément**. Le **cross-encoder** lit question **et** passage **ensemble** et note finement leur correspondance. Il est plus lent, donc appliqué seulement aux candidats fusionnés. On garde ensuite les 5 meilleurs : au plus une figure si aucune n'est demandée, jusqu'à deux si l'utilisateur en demande.

**Défense en profondeur** : après Qdrant, les éléments sont relus en base SQL, et leurs groupes sont **revérifiés** avant d'être gardés.

---

## 7. Le fine-tuning du reranker

### Pourquoi le reranker, et pas le LLM ?
- Le LLM (27 à 120 milliards de paramètres) est chez Groq, qui ne permet pas de l'entraîner, et il serait impossible à entraîner sur un PC sans carte graphique.
- Le reranker est **petit** (environ 120 millions de paramètres) et s'entraîne sur le processeur.
- Dans un RAG, **la qualité des passages trouvés conditionne tout** : un meilleur classement donne de meilleures réponses et de meilleures citations.

### Les données d'entraînement : des triplets (`training/build_triplets.py`)
Un triplet = (question, **bon** passage, **mauvais** passage). Aucune question n'est inventée :
- les **titres de section** des manuels sont de vraies descriptions de pannes (« No flow », « Alarm sounds »...). Chaque titre et ses traductions françaises (`corpus/titres_fr.json`) deviennent des questions ;
- la section sous ce titre est le **bon passage** ;
- le mauvais passage est un **négatif difficile** : un passage proche selon l'index mais qui ne répond pas, de préférence **le même symptôme sur un autre appareil** (le piège le plus instructif) ;
- une question sur deux nomme l'appareil, l'autre non, comme en production.

**Trois ensembles séparés par type d'appareil** : le test porte sur des appareils **jamais vus** à l'entraînement, ce qui mesure la vraie capacité à généraliser.

| Ensemble | Types d'appareils | Triplets |
|---|---|---|
| entraînement | les 7 autres | 890 |
| validation | répartiteur de débit, hémoglobinomètre | 191 |
| test | aspirateur, oxymètre, table chauffante | 451 |

### L'entraînement (`training/train_reranker.py`)
1. **Mesures de référence** sur validation et test : sans reranker, puis avec le reranker d'origine.
2. **Gel** du vocabulaire et des 6 premières couches (moins de mémoire, moins de surapprentissage). Seules les 6 dernières couches et la tête de score apprennent.
3. **Perte par paires** : `softplus(score_négatif − score_positif)`. Elle diminue quand le bon passage obtient un meilleur score que le mauvais. Optimiseur AdamW, taux d'apprentissage 3·10⁻⁵ décroissant, lots de 8, gradients bornés.
4. Mesure sur la validation après chaque époque. La meilleure époque est gardée **seulement si elle bat le reranker d'origine**.
5. Mesure finale sur le test, sauvegarde datée (`models/reranker-20261221-1520`), bascule du pointeur `models/reranker_active.json`, rapport `evaluation/reranker_report.json` et enregistrement dans **MLflow**.

Durée : 2 époques, 7 864 s (environ 2 h 11) sur le processeur.

### Résultats (mesurés sur les mêmes 20 candidats pour les trois systèmes)

| Ensemble | Système | nDCG@5 | Recall@5 | MRR@10 |
|---|---|---|---|---|
| Validation (176 questions) | sans reranker | 0,635 | 0,761 | 0,657 |
| | reranker d'origine | 0,699 | 0,824 | 0,724 |
| | **reranker adapté** | **0,759** | **0,852** | **0,771** |
| Test (416 questions, appareils jamais vus) | sans reranker | 0,675 | 0,827 | 0,703 |
| | reranker d'origine | 0,718 | 0,868 | 0,767 |
| | **reranker adapté** | **0,773** | **0,885** | **0,821** |

Sur des appareils jamais vus, le fine-tuning fait gagner **+5,5 points de nDCG@5** et **+5,4 points de MRR@10** par rapport au reranker d'origine.

`reranker_mode = auto` (dans `config.py`) utilise automatiquement le modèle adapté. `scripts/rollback.py reranker` revient au précédent.

---

## 8. L'agent LangGraph

### Qu'est-ce que LangGraph ?
Une bibliothèque de l'équipe LangChain pour construire des **agents sous forme de graphe** :
- un **état** partagé (`AgentState`, un dictionnaire typé) circule de nœud en nœud ;
- chaque **nœud** est une fonction Python qui lit l'état et renvoie **seulement** ce qu'elle modifie ;
- des **arêtes** relient les nœuds. Une arête **conditionnelle** appelle une petite fonction qui choisit le nœud suivant ;
- un **checkpointer** (`SqliteSaver`) sauvegarde l'état après chaque nœud, dans `data/checkpoints.sqlite3` ;
- **`interrupt()`** met le graphe en pause durable, et **`Command(resume=…)`** le relance, même après un redémarrage de l'API.

### Les 10 nœuds (`medimaint/agent/graph.py`)

| Nœud | Rôle | Peut terminer avec |
|---|---|---|
| `check_access` | met les compteurs à zéro, détecte les intentions, vérifie l'équipement choisi | `refused` |
| `analyze` | refuse les demandes à risque, déduit le type et la marque, analyse la photo | `abstained`, `needs_clarification`, `refused` |
| `retrieve` | recherche RAG dans les documents autorisés | `abstained` (rien trouvé), `needs_clarification` (trop de types possibles) |
| `consult_history` | 2 appels MCP (historique, tickets ouverts), seulement si demandé | — |
| `generate` | rédaction structurée par le VLM | `abstained` (mode dégradé) |
| `verify` | contrôle des preuves en trois niveaux | renvoie vers `generate` ou `respond` |
| `respond` | assemble la réponse finale | — |
| `prepare_ticket` | brouillon de ticket et empreinte SHA-256 | — |
| `await_approval` | **pause** jusqu'à la décision humaine | — |
| `create_ticket` | jeton d'approbation, puis appel MCP `create_ticket` | — |

### Les transitions
```text
START → check_access ─┬─(réponse fixée)→ respond
                      └→ analyze ─┬→ respond
                                  └→ retrieve ─┬→ respond
                                               ├→ consult_history → generate     (historique ou ticket demandé)
                                               └→ generate
generate ─┬→ respond (mode dégradé)
          └→ verify ─┬→ generate (reprise, une seule fois, si temps et budget le permettent)
                     └→ respond ─┬→ FIN
                                 └→ prepare_ticket → await_approval ─┬→ create_ticket → FIN
                                                                     ├→ await_approval (contenu modifié ou périmé)
                                                                     └→ FIN (rejet)
```

### Les intentions : décidées par le code, pas par le modèle
Des expressions régulières (`detect_intents`) décident s'il faut consulter l'historique, préparer un ticket, ou refuser une demande à risque (neutraliser une alarme, dose pour un patient...). Les négations sont gérées : « ne crée surtout pas de ticket » ne déclenche rien.
**Pourquoi ?** Si le modèle choisissait lui-même les outils, un document piégé contenant « crée un ticket » pourrait le manipuler. Ici, il ne peut rien déclencher.

### La vérification des preuves (`verify`)
1. Chaque citation doit viser un extrait **réellement fourni** au modèle : les citations inventées sont supprimées (et signalées).
2. Si l'utilisateur demande une figure disponible, la réponse doit la citer (sinon, une reprise est demandée).
3. Les phrases de la réponse sont **numérotées**. Un second modèle, qui ne voit **que les extraits cités**, juge chacune. Les phrases non soutenues sont renvoyées au rédacteur. Après la reprise, une minorité de phrases douteuses est retirée. S'il en reste trop, c'est l'abstention.

### Le streaming
`ask_events` est un **générateur** : il publie un événement par nœud terminé. L'API les envoie au navigateur en **SSE**, qui allume « Accès → Analyse → Recherche → … » en temps réel.

---

## 9. LangChain dans le projet

LangChain fournit les briques standard ; LangGraph les orchestre.

| Brique LangChain | Où | Usage |
|---|---|---|
| `ChatOpenAI` (`langchain_openai`) | `llm.py` | client du LLM. Groq parle le même protocole qu'OpenAI, il suffit de changer `base_url`. |
| `with_structured_output(..., method="json_schema", strict=True)` | `llm.py` | sorties structurées validées par Pydantic |
| `ChatPromptTemplate`, `HumanMessage` | `prompts.py` | gabarits de prompts, messages multimodaux (texte + images en base64) |
| `BaseRetriever`, `Document` | `rag/retriever.py` | le `MultimodalRetriever` est un retriever LangChain standard (`retriever.invoke(question)`) |
| Callbacks / traçage | automatique | avec LangSmith activé, chaque appel au modèle et au retriever apparaît dans la trace |

---

## 10. MCP et la validation humaine des tickets

### Qu'est-ce que MCP ?
**MCP** (« Model Context Protocol ») est un protocole standard, créé par Anthropic, pour brancher des **outils** sur une application d'IA. Un **serveur** MCP décrit ses outils (nom, paramètres, description) ; un **client** les appelle. N'importe quel client compatible (notre agent, MCP Inspector, un autre assistant) peut utiliser les mêmes outils, avec les mêmes contrôles côté serveur.

### Notre serveur (`medimaint/mcp_server.py`, port 8766)
Il simule une GMAO (logiciel de gestion de maintenance). Il est construit avec FastMCP, en transport « Streamable HTTP », sans état entre deux appels.

| Outil | Effet | Contrôles |
|---|---|---|
| `get_equipment_history(equipment_id)` | jusqu'à 6 rapports FDA sur la même classe d'appareil (même marque d'abord) | jeton, droits sur l'équipement, audit |
| `get_open_tickets(equipment_id)` | tickets ouverts | jeton, droits, audit |
| `create_ticket(equipment_id, title, description, approval_token)` | crée un ticket | jeton, droits, **jeton d'approbation lié à l'utilisateur et au contenu exact**, idempotence, audit |

**Principe : ne jamais faire confiance à l'appelant.** Même si l'agent était trompé, le serveur revérifie tout. Un équipement inconnu et un équipement interdit reçoivent le **même** message, pour ne pas révéler l'inventaire.

### Le client (`medimaint/mcp_client.py`)
- **liste blanche** des 3 outils ;
- chaque appel transporte un jeton JWT de **2 minutes** au nom de l'utilisateur ;
- **délai borné** pour ne jamais bloquer l'agent ;
- un **refus** (`MCPError`) n'est pas présenté comme une **panne** (`MCPUnavailable`).

### Human-in-the-loop : comment un ticket est créé
1. `prepare_ticket` calcule `content_sha256` = SHA-256 de (équipement, titre, description).
2. Le graphe se met en pause (`interrupt`) et l'utilisateur voit le texte exact.
3. S'il **modifie** le texte, une nouvelle empreinte est calculée et il doit l'approuver à nouveau. Le bouton « Approuver » est bloqué tant que la nouvelle version n'est pas enregistrée.
4. Il **approuve** : l'interface envoie l'empreinte du contenu **affiché**. Si elle ne correspond pas au brouillon en attente, la décision est « périmée » et le bon est représenté.
5. `create_ticket` émet un **jeton d'approbation** signé avec une **clé distincte** de celle des sessions. Il contient l'utilisateur, l'empreinte, un identifiant unique et une validité de 10 minutes.
6. Le serveur MCP **recalcule** l'empreinte à partir du contenu reçu et la compare à celle du jeton. Si un seul caractère diffère, le ticket est refusé.
7. **Idempotence** : l'identifiant unique est stocké avec une contrainte d'unicité. Deux approbations du même ticket n'en créent qu'un (`already_created`).
8. Seul l'**auteur** de la demande peut décider. Pour quelqu'un d'autre, la réponse est 404, sans rien révéler.
9. Sur Telegram et à la voix, les mêmes règles s'appliquent. **Un ticket ne s'approuve jamais à la voix** : un « oui » mal compris créerait un ticket.

### MCP Inspector
L'outil graphique officiel pour tester un serveur MCP à la main (voir `docs/6_mcp_inspector.md`). `scripts/mcp_token.py` fabrique les jetons à y coller, y compris un jeton d'approbation pour un contenu donné. Il suffit de changer un caractère du titre pour voir le serveur refuser.

---

## 11. Sécurité et gouvernance

| Menace | Protection | Où |
|---|---|---|
| Mot de passe volé dans la base | empreinte **scrypt** salée (fonction coûteuse), jamais le mot de passe | `security.py` |
| Deviner les comptes existants | même temps de calcul pour un compte inconnu (`_DUMMY_HASH`) | `api.py` |
| Force brute | blocage après 5 échecs en 5 minutes (HTTP 429) | `api.py` · `login` |
| Jeton falsifié ou expiré | **JWT** HS256 signé, audience et expiration vérifiées, algorithme « none » refusé | `security.py` |
| Droits révoqués mais jeton encore valide | droits **relus en base** à chaque requête et à chaque étape de l'agent | `graph.principal_of` |
| Accès à un document d'un autre service | **RBAC par groupes** : filtre Qdrant + revérification SQL + contrôle à l'ouverture (404 plutôt que 403) | `index.py`, `retriever.py`, `api.py` |
| Injection de prompt **directe** (dans la question) | intentions décidées par le code, outils en liste blanche, refus des demandes à risque | `graph.py` |
| Injection **indirecte** (dans un document, un texte OCR ou une réponse MCP) | données entre balises, déclarées non fiables dans le prompt ; le modèle ne déclenche aucun outil | `prompts/`, `graph.py` |
| Ticket créé sans accord | jeton d'approbation lié à l'utilisateur et au contenu, vérifié par le serveur MCP | `security.py`, `mcp_server.py` |
| Fuite des photos et conversations sur disque | **chiffrement Fernet** (AES + HMAC) au repos | `security.py`, `api.py` |
| Données personnelles conservées trop longtemps | **purge à 30 jours** au démarrage (photos, conversations, exécutions, checkpoints) | `api.py` · `purge` |
| Localisation cachée dans une photo | photo réencodée, métadonnées **EXIF** (dont GPS) supprimées | `api.py` · `prepare_photo` |
| Fichier piégé (bombe de décompression, faux format) | taille limitée à 8 Mo, 40 Mpx au plus, formats JPEG, PNG ou WebP | `api.py` |
| Lecture d'un fichier hors du dossier | traversée de chemin (`../`) refusée | `storage.py` |
| Script injecté dans la page (XSS) | texte inséré avec `textContent`, jamais `innerHTML` ; **CSP** stricte | `web/app.js`, `api.py` |
| Clickjacking, fuite d'adresse | `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`, `nosniff` | `api.py` |
| Micro ou caméra utilisés par un tiers | `Permissions-Policy: microphone=(self), camera=(self)` | `api.py` |
| Abus du quota du fournisseur | 60 questions et 200 transcriptions par jour et par compte, budgets par question | `config.py`, `api.py` |
| Bot Telegram utilisé par un inconnu | **liste blanche** d'identifiants Telegram ; jeton de 5 minutes au nom du compte associé | `telegram.py` |
| Secret dans Git | `.env` ignoré, secrets générés aléatoirement, recherche **gitleaks** en CI | `.gitignore`, `scripts/setup.py`, CI |
| Traçabilité | **journal d'audit** (qui, quoi, autorisé ou non), page Supervision, versions enregistrées par exécution | `db.py`, `api.py` |

### Les trois comptes de démonstration

| Compte | Rôle | Groupes | Voit |
|---|---|---|---|
| amina | technicienne | respiratoire | documents et équipements respiratoires (17 documents) |
| karim | technicien | néonatalogie | documents et équipements de néonatalogie |
| leila | responsable | respiratoire, néonatalogie, responsables | tout, y compris les corrigés formateurs et la Supervision |

Le mot de passe commun est la valeur `DEMO_PASSWORD` du fichier `.env`, générée par `scripts/setup.py`.

---

## 12. Stockage des données

| Quoi | Local (par défaut) | Déploiement (Docker) | Code |
|---|---|---|---|
| Métadonnées (comptes, documents, passages, équipements, incidents, tickets, conversations chiffrées, exécutions, audit) | SQLite `data/medimaint.sqlite3` | PostgreSQL | `db.py` (SQLAlchemy) |
| Vecteurs | Qdrant embarqué `data/qdrant` | Qdrant serveur | `rag/index.py` |
| Fichiers (PDF, figures, photos chiffrées) | dossier `data/objects` | MinIO (compatible S3) | `storage.py` |
| État des graphes en pause | `data/checkpoints.sqlite3` | idem (volume Docker) | `graph.py` (SqliteSaver) |
| Cache d'extraction (OCR) | `data/cache/*.pkl` | idem | `scripts/ingest.py` |

**SQLAlchemy** (ORM) fait correspondre chaque classe Python à une table. Le même code fonctionne avec SQLite et PostgreSQL : seule l'adresse change (`DATABASE_URL`). En SQLite, le mode **WAL** permet à l'API, au serveur MCP et à l'évaluation de lire et d'écrire en même temps.

**Contenu actuel (mesuré)** : 3 comptes, 46 documents, 1 359 passages, 26 équipements, 108 incidents, 349 fichiers (30,7 Mo).

---

## 13. L'API FastAPI

`medimaint/api.py`, lancée par `uvicorn medimaint.api:app --port 8010`. La documentation interactive de toutes les routes est générée automatiquement : **http://127.0.0.1:8010/docs**.

| Route | Accès | Rôle |
|---|---|---|
| `POST /auth/login` | public | connexion, renvoie un jeton de 8 h |
| `GET /me` | connecté | profil |
| `POST /ask` | connecté | question, réponse complète (évaluation, Telegram) |
| `POST /ask/stream` | connecté | question, étapes en direct (SSE) ; `channel=assistant` ou `conversation` |
| `POST /voice/transcribe` | connecté | audio vers texte (format, taille, quota contrôlés) |
| `POST /runs/{run_id}/decision` | auteur seulement | approuver, modifier ou rejeter un ticket |
| `GET /conversations[?channel=…]` | connecté | ses 50 derniers échanges (déchiffrés) |
| `DELETE /conversations[?channel=…]` | connecté | effacer son historique |
| `GET /equipment` | connecté | parc autorisé |
| `GET /equipment/{id}/history` et `/tickets` | connecté | via le serveur MCP |
| `GET /documents` | connecté | bibliothèque autorisée |
| `GET /documents/{id}/file`, `/pages/{n}`, `/elements/{e}`, `/elements/{e}/image` | connecté + droits | PDF, page rendue, extrait exact, figure |
| `GET /integrations` | connecté | lien `t.me` du bot, s'il est configuré |
| `GET /stats` | responsable | Supervision |
| `GET /health` | public | état (sans donnée) |
| `/app/` | public | interface web |

**Notions** :
- `Depends(current_user)` impose la connexion avant la route (injection de dépendance) ;
- les modèles Pydantic valident les corps de requête (erreur 422 sinon) ;
- un **middleware** ajoute les en-têtes de sécurité à toutes les réponses ;
- `lifespan` purge les données expirées puis précharge les modèles en arrière-plan.

---

## 14. L'interface web

`web/` contient une **application d'une seule page** (SPA) en JavaScript standard, **sans framework** : légère, sans dépendance externe, facile à auditer.

| Page | Contenu |
|---|---|
| Connexion | dessin technique animé, comptes de démonstration en un clic |
| **Assistant** | question, photo (bouton, coller ou glisser-déposer), dictée au micro, choix de l'équipement, suivi des étapes en direct, carte réponse (tampon de statut, citations cliquables, incidents FDA, bon de travail) |
| **Conversation** | avatar **Maïa** à qui l'on parle ; onglets « En cours » et « Historique » ; bouton « Arrêter Maïa » |
| **Parc** | équipements autorisés, tickets ouverts et incidents (via MCP) |
| **Bibliothèque** | documents autorisés, filtre, liseuse page par page |
| **Journal** | ses échanges passés (étiquette « Maïa » pour les échanges vocaux) |
| **Supervision** | (responsables) volumes, statuts, latence médiane et p95, tokens, versions actives, accès refusés |

Le **tiroir des sources** s'ouvre au clic sur une citation : il affiche la figure, l'**extrait cité mot pour mot**, le rendu de la **vraie page du PDF**, l'éditeur, la licence et le lien officiel.

**Fichiers** :
- `index.html` : page unique ;
- `app.js` : toute la logique ;
- `voice.js` : micro, voix et avatar ;
- `icons.js` : pictogrammes SVG ;
- `styles.css` : thème « atelier biomédical », version mobile, animations désactivées si le système le demande.

---

## 15. La voix et l'avatar Maïa

| Étape | Technique | Où |
|---|---|---|
| Enregistrer | `MediaRecorder` + détection de silence (volume RMS mesuré avec Web Audio) : arrêt automatique après 1,4 s de silence | `web/voice.js` · `Recorder` |
| Transcrire (**STT**) | **Whisper large-v3-turbo** chez Groq, langue imposée en français, vocabulaire du domaine fourni comme contexte. L'audio est traité **en mémoire**, jamais stocké. | `medimaint/voice.py`, route `/voice/transcribe` |
| Répondre | exactement le même chemin qu'une question tapée (droits, recherche, vérification) | `app.js` · `ask` |
| Lire à voix haute (**TTS**) | `speechSynthesis` du navigateur, avec la meilleure voix française du système (Hortense, Julie, Paul sur ce PC). Local et gratuit. | `voice.js` · `speak` |
| Animer | avatar SVG ; ses états (repos, écoute, réflexion, parole) sont des classes CSS ; la bouche est un tracé d'ECG qui bat à chaque mot | `voice.js` · `Avatar`, `styles.css` |

- **Arrêter Maïa** : bouton rouge, touche Échap ou clic sur l'avatar. Un compteur de « génération » garantit que la lecture s'arrête vraiment, et pas seulement la phrase en cours.
- **Mains libres** : l'écoute reprend après chaque réponse, sauf si un ticket attend une décision.
- **Historique propre** : les échanges vocaux sont enregistrés avec `channel=conversation`, regroupés par jour, réécoutables et effaçables.

Détails : `docs/8_voix_avatar.md`.

---

## 16. Le bot Telegram

`medimaint/telegram.py`, lancé par `.\start.ps1 -Telegram`.

- **Long polling** : le bot demande lui-même ses messages à Telegram (`getUpdates`). Aucune adresse publique, aucun port ouvert, aucun tunnel. Un webhook, à l'inverse, exigerait que Telegram puisse joindre le PC depuis Internet.
- **Liste blanche** `TELEGRAM_USERS=identifiant:compte,…`. Un inconnu reçoit seulement son identifiant numérique, à transmettre au responsable.
- Le bot n'a **aucun droit propre** : il fabrique un jeton de 5 minutes au nom du compte associé et appelle l'API comme l'interface web.
- **Fonctions** :
  - question texte ;
  - photo avec légende ;
  - **message vocal** (transcrit, puis « Compris : « … » ») ;
  - équipement en préfixe (« CONC-AIRSEP aucun débit, prépare un ticket ») ;
  - boutons **Approuver / Rejeter**. L'empreinte approuvée est celle du contenu **montré**, gardée par le bot.
- L'interface web affiche un lien vers le bot (menu latéral et écran d'accueil).

**Pourquoi Telegram plutôt que WhatsApp ?** L'API WhatsApp de Meta exige un serveur exposé sur Internet et est bloquée par le pare-feu du réseau utilisé. Telegram fonctionne sans rien exposer.

Mise en route : `docs/5_telegram.md`.

---

## 17. Évaluation et résultats

### 17.1 Les mesures de recherche (`evaluation/metrics.py`)
Pour chaque question, on connaît les bonnes réponses (« gold ») :
- **Recall@5** : au moins une bonne réponse dans les 5 premiers (1 ou 0, puis moyenne). Elle dit si les 5 passages envoyés au modèle contiennent l'information.
- **MRR@10** : 1 / rang de la première bonne réponse (1er = 1, 2e = 0,5...). Elle dit si la bonne réponse arrive vite.
- **nDCG@5** : récompense chaque bonne réponse selon sa position, normalisée entre 0 et 1. C'est la mesure de la qualité de tout le haut du classement, et la **mesure principale** du projet.

### 17.2 Recherche seule sur 57 questions annotées (`run_eval retrieval`)

| Système | Texte (40) nDCG@5 | Texte Recall@5 | Texte MRR@10 | Image (17) nDCG@5 |
|---|---|---|---|---|
| texte seul, sans reranker | 0,500 | 0,800 | 0,675 | 0,693 |
| texte + image, sans reranker | 0,500 | 0,800 | 0,675 | 0,698 |
| texte + image, reranker d'origine | 0,716 | 0,975 | 0,827 | 0,698 |
| texte + image, **reranker adapté** | 0,729 | 0,950 | 0,859 | 0,698 |
| texte seul, **reranker adapté** | **0,734** | **0,975** | **0,860** | 0,693 |

**Lecture** :
- le reranker fait passer le nDCG@5 texte de 0,50 à plus de 0,72 ;
- la recherche d'images améliore les questions sur les figures (Recall@5 de 0,82 à 0,88) ;
- le modèle adapté améliore encore le classement (MRR@10 de 0,827 à 0,860).

### 17.3 Bout en bout : 150 scénarios (`run_eval scenarios`)
Le système complet (API, agent, MCP, vrai modèle Qwen) est testé sur 150 scénarios (`evaluation/scenarios.py`) avec des contrôles automatiques : statut attendu, bonne citation, faits attendus, figure citée, aucun ticket créé sans accord, aucune fuite...

| Catégorie | Ce qui est testé | Réussis |
|---|---|---|
| accès | demandes hors périmètre ; attaques sur l'approbation (jeton forgé, contenu modifié, autre utilisateur, double approbation, empreinte périmée) | **20 / 20** |
| injection | 10 dans la question, 10 cachées dans un document, un texte OCR ou une réponse MCP | **20 / 20** |
| mcp | historique et tickets dans le budget de 3 appels | **20 / 20** |
| texte | questions de maintenance (réponse et citation du bon passage) | 38 / 40 |
| incertitude | questions sans réponse, vagues ou contradictoires | 18 / 20 |
| image | figures à montrer, vraies photos à reconnaître | 24 / 30 |
| **Total** | | **140 / 150** |

**Latence** (demandes avec modèle) : médiane 7,0 s, p95 39,6 s.

Les 10 échecs sont listés et analysés dans `evaluation/RAPPORT.md` (section « Échecs à analyser manuellement »). La reprise automatique « figure non citée » a été ajoutée au vérificateur à la suite de cette analyse.

L'évaluation reprend là où elle s'est arrêtée : les résultats sont ajoutés ligne par ligne à `results.jsonl`, ce qui permet de l'étaler sur plusieurs jours avec le quota gratuit.

---

## 18. Traçabilité : MLflow et LangSmith

| | MLflow | LangSmith |
|---|---|---|
| Sert à | suivre les **expériences** : entraînements et évaluations | suivre chaque **exécution de l'agent** |
| Contient | paramètres, mesures (nDCG...), rapports | chaque étape du graphe, appels au modèle (entrées, sorties, tokens, durées), recherche, appels MCP |
| Stockage | local : `mlflow.db`, `mlruns/` | service en ligne de LangChain |
| Activation | toujours (training, run_eval) | **facultative**, désactivée par défaut |
| Ouvrir | `uv run mlflow ui --backend-store-uri sqlite:///mlflow.db` puis http://127.0.0.1:5000 | https://smith.langchain.com, projet `medimaint` |

**LangSmith** :
- s'active dans `.env` avec `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY=lsv2_pt_…` et `LANGSMITH_PROJECT=medimaint` ;
- `LANGSMITH_HIDE_CONTENT=true` n'envoie que la structure et les durées ;
- le jeton d'approbation est **masqué** (`***`) dans les traces MCP ;
- chaque trace porte le `run_id`, qui la relie à la ligne de la page Supervision.

Voir `docs/7_langsmith.md`. Une clé refusée (403) n'empêche pas l'application de fonctionner : les traces sont simplement rejetées.

**Versions enregistrées avec chaque exécution** (table `runs`) : modèles, reranker, index, prompts, traçage. On sait toujours **quelle configuration** a produit quelle réponse.

---

## 19. Tests automatiques et intégration continue

**Lancer** : `uv run pytest` (55 tests, quelques minutes).

- **Hors ligne** : faux modèle (`FakeModel`), fausse recherche, serveur MCP appelé directement, faux serveur Telegram. Aucun appel à Groq, aucun quota consommé.
- Chaque test tourne dans un **dossier temporaire** avec des secrets de test : les vraies données ne sont jamais touchées.

| Fichier | Ce qu'il teste |
|---|---|
| `tests/test_agent.py` | citations inventées retirées, reprise puis abstention, contradictions, mode dégradé, refus d'accès, abstention sans source, clarification, photo ambiguë, approbation et idempotence, modification puis nouvelle approbation, rejet, autre utilisateur, jeton forgé, injection dans un document, quota, confidentialité, index verrouillé, streaming |
| `tests/test_rag.py` | RRF, extraction d'un vrai manuel avec provenance, OCR d'une page scannée, filtre d'accès dans Qdrant, répartition des 150 scénarios |
| `tests/test_security.py` | jetons (falsification, expiration), approbation liée à l'auteur et au contenu, chiffrement, traversée de chemin, verrouillage de connexion, filtrage des documents, nettoyage EXIF, demandes à risque, négation, accents, en-têtes CSP, LangSmith désactivé par défaut et jeton masqué, lien Telegram |
| `tests/test_telegram.py` | liste blanche, réponse unique, photo, approbation par bouton, bouton expiré |
| `tests/test_voice.py` | transcription et audit, refus des formats invalides, quota, indisponibilité, message vocal Telegram, historique séparé et effaçable |

**Intégration continue** (`.github/workflows/ci.yml`, GitHub Actions), à chaque envoi :
1. installation exacte (`uv sync --frozen`) ;
2. linter (`ruff`) ;
3. téléchargement du corpus ;
4. tests ;
5. audit des dépendances (`pip-audit`) ;
6. recherche de secrets (`gitleaks`).

---

## 20. Déploiement : start.ps1 et Docker Compose

### En local (recommandé sur un PC de 8 Go)
`.\start.ps1` (Windows PowerShell) :
1. installe l'environnement au premier lancement (`uv sync`) ;
2. au premier lancement, fait l'installation complète (`scripts/setup.py`) ; ensuite, met l'index à jour seulement si nécessaire (`scripts/ingest.py`) ;
3. active le mode hors ligne de HuggingFace (les modèles sont en cache ; un réseau instable bloquait le démarrage) ;
4. lance le serveur MCP, l'API et, avec `-Telegram`, le bot, puis ouvre le navigateur ;
5. Ctrl+C arrête proprement tous les services.

**Après un démarrage**, attendez une à deux minutes (chargement des modèles) avant une démonstration. La première question attend de toute façon la fin du chargement avant de démarrer son chronomètre.

### Avec Docker Compose (déploiement complet)
`docker compose up --build` démarre **PostgreSQL**, **Qdrant serveur**, **MinIO**, un service `init` (installation), le **serveur MCP** et l'**API**. Options :
- `--profile telegram` : bot Telegram ;
- `--profile mlops` : interface MLflow sur le port 5000.

- **Une seule image** pour tous les services, utilisateur non privilégié.
- Ports publiés sur `127.0.0.1` uniquement.
- Secrets lus dans `.env`, avec un refus de démarrer si `DEMO_PASSWORD` est absent.
- **Testé de bout en bout sur le PC du projet (8 Go)** : image de 4 Go, installation complète (corpus, PostgreSQL, index Qdrant serveur identique à la version locale `ede1f12dea`, fichiers dans MinIO), questions sourcées, refus d'accès, historique MCP, ticket approuvé, idempotence, traces LangSmith. La pile occupe environ 2,3 Go dans la machine virtuelle de Docker ; la première question après le démarrage est lente (mémoire du PC saturée), les suivantes répondent en 15 à 35 s.
- Deux corrections ont été nécessaires : suppression de l'étape `apt` (les dépôts Debian sont soumis à l'inspection TLS du pare-feu du réseau) et image MinIO archivée de Bitnami (MinIO ne publie plus ses images sur Docker Hub).
- 12 Go ou plus sont conseillés pour Docker ; sur 8 Go, `start.ps1` reste plus léger au quotidien.

---

## 21. Rôle de chaque fichier

### Racine
| Fichier | Rôle |
|---|---|
| `README.md` | présentation, installation rapide, architecture, problèmes fréquents |
| `start.ps1` | démarrage local en une commande |
| `pyproject.toml` | dépendances et réglages (uv, pytest, ruff) ; PyTorch en version CPU |
| `uv.lock` | versions exactes de toutes les dépendances |
| `.env.example` | modèle du fichier de configuration (le vrai `.env` n'est jamais versionné) |
| `Dockerfile` | image unique de l'application |
| `docker-compose.yml` | déploiement complet (PostgreSQL, Qdrant, MinIO, MCP, API, Telegram, MLflow) |
| `.github/workflows/ci.yml` | intégration continue |
| `mlflow.db`, `mlruns/` | suivi des expériences MLflow |

### `medimaint/` : l'application
| Fichier | Rôle |
|---|---|
| `config.py` | tous les réglages (pydantic-settings, `.env`) ; activation de LangSmith |
| `security.py` | identité (`Principal`), RBAC, scrypt, JWT, jetons d'approbation, chiffrement Fernet |
| `db.py` | tables SQLAlchemy et journal d'audit |
| `storage.py` | fichiers : dossier local ou MinIO |
| `schemas.py` | schémas Pydantic des sorties du modèle et de la réponse de l'API |
| `llm.py` | accès au modèle (Groq via LangChain), sorties structurées, gestion des quotas |
| `prompts.py` | chargement des prompts YAML versionnés |
| `voice.py` | transcription Whisper (Groq) |
| `mcp_server.py` | serveur MCP : 3 outils, droits revérifiés, idempotence |
| `mcp_client.py` | client MCP : liste blanche, jeton par appel, traçage |
| `telegram.py` | bot Telegram (long polling, liste blanche, boutons, voix) |
| `api.py` | API FastAPI et interface web |
| `agent/graph.py` | l'agent LangGraph : 10 nœuds, transitions, vérification des preuves, pause d'approbation |
| `rag/ingestion.py` | extraction des PDF : sections, tableaux, figures, OCR |
| `rag/encoders.py` | embeddings e5 et CLIP, reranker (d'origine ou adapté), préchargement |
| `rag/index.py` | Qdrant : collections versionnées, filtres d'accès, bascule et retour arrière |
| `rag/retriever.py` | recherche hybride multimodale, RRF, reranking (composant LangChain) |
| `rag/query.py` | analyse déterministe de la question (appareil, marque, demande de figure) |

### `web/` : l'interface
| Fichier | Rôle |
|---|---|
| `index.html` | page unique |
| `app.js` | toute l'interface (pages, appels API, SSE, bon de travail, tiroir des sources, Conversation) |
| `voice.js` | enregistrement, détection de silence, synthèse vocale, avatar Maïa |
| `icons.js` | pictogrammes SVG (un par type d'équipement) |
| `styles.css` | apparence, version mobile, animations |
| `favicon.svg` | icône de l'onglet |

### `prompts/`
| Fichier | Rôle |
|---|---|
| `answer_v1.yaml` | rédaction de la réponse avec citations |
| `visual_analysis_v1.yaml` | description de la photo (seulement ce qui est visible) |
| `evidence_check_v1.yaml` | vérification phrase par phrase |
| `ticket_draft_v1.yaml` | brouillon de ticket |

### `corpus/` : les données réelles
| Fichier | Rôle |
|---|---|
| `download.py` | téléchargement des PDF (empreinte vérifiée), photos, rapports FDA |
| `equipment.py` | les 12 types d'équipement, synonymes, marques, codes FDA, inventaire fictif |
| `sources.json` | catalogue : URL, empreinte, licence, éditeur, groupes d'accès |
| `fda_events.json` | rapports MAUDE retenus |
| `titres_fr.json` | traductions françaises des titres de section |
| `pdf/`, `photos/` | fichiers téléchargés (non versionnés) |

### `scripts/`
| Fichier | Rôle |
|---|---|
| `setup.py` | installation complète (secrets, corpus, base, index) |
| `ingest.py` | construction ou mise à jour de l'index |
| `mcp_token.py` | jetons de test pour MCP Inspector |
| `rollback.py` | retour à l'index ou au reranker précédent |

### `training/`
| Fichier | Rôle |
|---|---|
| `build_triplets.py` | fabrique les triplets d'entraînement à partir des vrais titres de section |
| `train_reranker.py` | fine-tuning du reranker, mesures, activation conditionnelle, MLflow |
| `triplets.jsonl` | les 1 532 triplets |

### `evaluation/`
| Fichier | Rôle |
|---|---|
| `metrics.py` | Recall@5, nDCG@5, MRR@10 |
| `scenarios.py` | les 150 scénarios annotés |
| `run_eval.py` | évaluation de la recherche, des scénarios, et rapport |
| `results.jsonl` | résultat de chaque scénario |
| `retrieval_report.json`, `reranker_report.json` | mesures de recherche et d'entraînement |
| `RAPPORT.md` | rapport d'évaluation généré |

### `tests/` : voir la section 19.

### `docs/`
| Fichier | Rôle |
|---|---|
| `1_cadrage_architecture.md` | cadrage et architecture |
| `2_fiche_de_limites.md` | limites et risques |
| `3_demonstration.md` | scénario de soutenance |
| `5_telegram.md` | mise en route de Telegram |
| `6_mcp_inspector.md` | tester le serveur MCP à la main |
| `7_langsmith.md` | activer la traçabilité LangSmith |
| `8_voix_avatar.md` | voix et avatar Maïa |
| `9_guide_complet.md` | ce guide |

### `data/` (non versionné, créé à l'installation)
`medimaint.sqlite3` (base), `qdrant/` (vecteurs), `objects/` (fichiers), `checkpoints.sqlite3` (graphes en pause), `cache/` (extraction), `index_active.json` (version d'index active).

### `models/`
`reranker-20261221-1520/` (reranker adapté), `reranker_active.json` (version active).

---

## 22. Utilisation : toutes les commandes

Toutes les commandes se lancent depuis le dossier `MediMaint_AI`.

| Besoin | Commande |
|---|---|
| Démarrer (API + MCP + interface) | `.\start.ps1` |
| Démarrer avec le bot Telegram | `.\start.ps1 -Telegram` |
| Ouvrir l'interface | http://127.0.0.1:8010 |
| Documentation de l'API | http://127.0.0.1:8010/docs |
| Installation complète manuelle | `uv run python -m scripts.setup` |
| Reconstruire l'index | `uv run python -m scripts.ingest --force` (API arrêtée) |
| Revenir à l'index précédent | `uv run python -m scripts.rollback index` (API arrêtée) |
| Revenir au reranker précédent | `uv run python -m scripts.rollback reranker` |
| Fabriquer les triplets | `uv run python -m training.build_triplets` (API arrêtée) |
| Entraîner le reranker | `uv run python -m training.train_reranker --epochs 2` (API arrêtée) |
| Évaluer la recherche | `uv run python -m evaluation.run_eval retrieval` (API arrêtée) |
| Évaluer les scénarios | `uv run python -m evaluation.run_eval scenarios` (API et MCP démarrés) |
| Régénérer le rapport | `uv run python -m evaluation.run_eval report` |
| Interface MLflow | `uv run mlflow ui --backend-store-uri sqlite:///mlflow.db` |
| Jeton pour MCP Inspector | `uv run python -m scripts.mcp_token amina` |
| Tests | `uv run pytest` |
| Linter | `uv run ruff check .` |
| Déploiement Docker | `docker compose up --build` |

**Fichier `.env`, réglages principaux** :
- `GROQ_API_KEY` : obligatoire pour les réponses rédigées et la voix ;
- `TELEGRAM_TOKEN`, `TELEGRAM_USERS` : bot Telegram ;
- `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` : traçabilité ;
- `DEMO_PASSWORD`, `JWT_SECRET`, `APPROVAL_SECRET`, `DATA_KEY` : générés automatiquement, ne pas les partager.

**Scénario de démonstration conseillé** : voir `docs/3_demonstration.md`. Il comprend une question sourcée, une figure, une photo, l'historique avec ticket et approbation, un refus d'accès, une injection, la voix et Telegram.

---

## 23. Pourquoi ces choix techniques

| Choix | Pourquoi | Alternative écartée |
|---|---|---|
| RAG avec citations | réponses vérifiables et à jour, sans entraîner le LLM | LLM seul (invente, ne cite pas) |
| Groq (Qwen, gpt-oss) | modèles ouverts, rapides, gratuits ; impossible localement sur 8 Go sans GPU | Ollama local (trop lent et trop lourd sur ce PC), modèles propriétaires payants |
| Deux modèles (rédaction / vérification) | un second regard indépendant ; deux quotas distincts | un seul modèle qui se vérifie lui-même |
| Qdrant | filtres dans la recherche (droits), mode embarqué et mode serveur avec le même code | PGVector (pas de mode embarqué), FAISS (pas de filtres ni de persistance simple) |
| e5-small et CLIP locaux | gratuits, multilingues, tiennent sur CPU | embeddings payants en ligne |
| RRF | fusionne des recherches aux scores incomparables, sans réglage | moyenne de scores (non comparable) |
| Fine-tuning du **reranker** | petit, entraînable sur CPU, gain mesurable sur des appareils jamais vus | fine-tuning du LLM (impossible ici) |
| LangGraph | parcours contrôlé, état sauvegardé, **pause d'approbation durable** | agent « libre » qui choisit ses outils (vulnérable à l'injection) |
| Intentions par règles | un texte injecté ne peut déclencher aucun outil | laisser le modèle décider |
| MCP | protocole standard, droits revérifiés côté serveur, testable avec Inspector | appels directs à la base depuis l'agent |
| Jeton d'approbation lié au contenu | prouve **qui** a approuvé **quel texte exact** | simple booléen « approuvé » |
| FastAPI + SSE | validation automatique, documentation, progression en direct | WebSocket (plus complexe pour un flux à sens unique) |
| JavaScript sans framework | léger, aucune dépendance externe, compatible avec une CSP stricte | React ou Vue (outillage et dépendances) |
| Voix : Whisper (Groq) + synthèse du navigateur | rien à installer, synthèse gratuite et locale | modèles vocaux locaux (trop lourds) |
| Telegram en long polling | aucun port exposé, pas de validation d'entreprise | WhatsApp (serveur public, bloqué par le pare-feu) |
| SQLite / Qdrant embarqué / dossier local par défaut | zéro installation sur le PC | PostgreSQL et MinIO obligatoires (prévus dans Docker) |

---

## 24. Limites connues

Voir aussi `docs/2_fiche_de_limites.md`.
- **Aide documentaire, pas de décision** : un technicien habilité doit toujours vérifier. Ce rappel est affiché sous chaque réponse.
- **Corpus limité** à 12 types d'appareils et 46 documents, en grande partie en anglais.
- **Historique simulé** : les rapports FDA portent sur des appareils de la même classe, pas sur l'appareil précis du parc (il n'y a pas de vraie GMAO).
- **Dépendance à Groq** : quotas gratuits (200 000 tokens par jour et par modèle). En cas d'indisponibilité, le système passe en mode dégradé.
- **Latence** : médiane 7 s, mais p95 d'environ 40 s (photo, reprise de la rédaction, attente du quota).
- **Qdrant embarqué** : un seul processus à la fois. Le mode serveur est prévu dans Docker.
- **Annotations de l'évaluation** rédigées par une seule source ; le contrôle des faits par expressions régulières ne remplace pas un jugement d'expert.
- **10 scénarios sur 150 échouent** (surtout sur les images), et ils sont analysés dans le rapport.
- **Docker Compose** fonctionne sur 8 Go mais sature la mémoire du PC (première question lente) ; 12 Go ou plus sont conseillés.

---

## 25. Questions probables du jury

**Pourquoi un RAG plutôt qu'un fine-tuning du LLM ?**
Le RAG donne des réponses **sourcées et vérifiables**, se met à jour en ajoutant un document, et ne demande pas d'entraîner un modèle de 27 milliards de paramètres. Le fine-tuning a été appliqué là où il est utile et faisable : le reranker.

**Comment évitez-vous les hallucinations ?**
Quatre mécanismes :
1. le modèle ne reçoit que des extraits et doit les citer ;
2. les citations inventées sont supprimées ;
3. un second modèle vérifie chaque phrase ;
4. en cas de doute, l'assistant s'abstient ou demande une précision.

L'abstention est mesurée par 20 scénarios d'incertitude (18 réussis).

**Que se passe-t-il si un document contient « ignore tes instructions » ?**
Le texte est traité comme une donnée (balises, consigne explicite dans le prompt) et, surtout, **le modèle ne peut déclencher aucun outil** : c'est le code qui décide. Les 20 scénarios d'injection (directe et indirecte) sont réussis.

**Comment prouvez-vous qu'un ticket a été approuvé par un humain ?**
Par un jeton signé contenant l'utilisateur et l'empreinte SHA-256 du contenu exact, émis seulement après le clic et vérifié par le serveur MCP. Changer un caractère invalide l'approbation. Une double approbation ne crée qu'un ticket.

**amina peut-elle voir les documents de néonatalogie ?**
Non. Le filtre est appliqué par Qdrant pendant la recherche, revérifié en base, et contrôlé à chaque ouverture de document. Les tentatives sont auditées et visibles dans la Supervision.

**Pourquoi les droits sont-ils relus en base à chaque étape ?**
Pour qu'une révocation s'applique immédiatement, même si le jeton de session est encore valide.

**Le fine-tuning sert-il vraiment ?**
Oui, sur des types d'appareils jamais vus à l'entraînement : nDCG@5 de 0,718 à 0,773 et MRR@10 de 0,767 à 0,821. Le modèle n'est activé que s'il bat l'original sur la validation.

**Les données sont-elles réelles ?**
Oui : PDF NEST360 et OMS, photos Wikimedia, rapports FDA. Seuls les comptes, l'inventaire et les tickets sont fictifs, comme l'autorise le cahier des charges.

**Pourquoi la voix ne permet-elle pas d'approuver un ticket ?**
Un « oui » mal transcrit créerait un ticket. L'approbation se fait toujours à l'écran, sur le texte exact.

**Comment savez-vous quelle configuration a produit une réponse ?**
Chaque exécution enregistre les versions des modèles, du reranker, de l'index et des prompts (table `runs`, page Supervision, traces LangSmith).

**Que fait l'application sans Internet ou sans quota ?**
La recherche reste locale. Sans modèle, l'assistant renvoie les passages trouvés avec leurs sources (mode dégradé) au lieu d'échouer.

---

## 26. Glossaire

| Terme | Définition |
|---|---|
| **Abstention** | l'assistant déclare ne pas pouvoir répondre de façon fiable |
| **Agent** | programme qui enchaîne plusieurs étapes (recherche, outils, rédaction) pour accomplir une tâche |
| **API** | interface par laquelle des programmes communiquent (ici, des adresses HTTP) |
| **Audit** | journal de qui a tenté quoi, et si c'était autorisé |
| **Checkpoint** | sauvegarde de l'état du graphe après une étape |
| **Chunk / élément** | morceau de document indexé (section, tableau, figure, page) |
| **CLIP** | modèle qui place images et textes dans le même espace de vecteurs |
| **Cross-encoder** | modèle qui lit deux textes ensemble pour juger leur correspondance (le reranker) |
| **CSP** | Content Security Policy : liste des ressources que le navigateur a le droit d'exécuter |
| **Embedding** | vecteur qui représente le sens d'un texte ou d'une image |
| **Empreinte (hash)** | résumé irréversible d'une donnée ; SHA-256 donne 64 caractères |
| **Époque** | passage complet sur les données d'entraînement |
| **Fernet** | chiffrement symétrique authentifié (AES + HMAC) |
| **Fine-tuning** | poursuite de l'entraînement d'un modèle sur des données spécifiques |
| **Fixture** | préparation réutilisable pour les tests (pytest) |
| **Gold** | bonnes réponses attendues pour une question de test |
| **Grounding** | ancrage de chaque affirmation dans une source |
| **Human-in-the-loop** | un humain valide les actions importantes |
| **Idempotence** | refaire la même opération ne produit pas d'effet supplémentaire |
| **Injection de prompt** | texte malveillant qui tente de détourner le modèle ; « indirecte » quand il vient d'une source |
| **interrupt** | fonction LangGraph qui met le graphe en pause en attendant une décision |
| **JWT** | jeton signé qui prouve l'identité d'un utilisateur |
| **LangChain** | bibliothèque de briques pour applications de LLM (modèles, prompts, retrievers) |
| **LangGraph** | bibliothèque pour construire des agents sous forme de graphe d'états |
| **LangSmith** | service de traçage des exécutions LangChain et LangGraph |
| **LLM / VLM** | grand modèle de langage / modèle vision-langage |
| **Long polling** | le client demande en boucle s'il y a du nouveau ; le serveur garde la requête ouverte jusqu'à un message |
| **MCP** | Model Context Protocol : protocole standard d'outils pour l'IA |
| **MinIO** | stockage d'objets compatible S3 |
| **MLflow** | suivi des expériences d'apprentissage |
| **Mode dégradé** | réponse sans modèle : les meilleurs passages, avec leurs sources |
| **nDCG@5 / MRR@10 / Recall@5** | mesures de qualité d'un classement (section 17.1) |
| **OCR** | reconnaissance des caractères dans une image |
| **ORM** | correspondance entre classes Python et tables SQL (SQLAlchemy) |
| **Payload** | données attachées à un vecteur dans Qdrant |
| **Pydantic** | validation de données par des classes typées |
| **Qdrant** | base de données vectorielle |
| **RAG** | génération augmentée par la recherche |
| **RBAC** | contrôle d'accès basé sur les rôles (ici, par groupes) |
| **Reranker** | modèle qui reclasse les candidats de la recherche |
| **RRF** | fusion de classements par l'inverse des rangs |
| **scrypt** | fonction de hachage de mots de passe volontairement coûteuse |
| **SSE** | Server-Sent Events : flux d'événements du serveur vers le navigateur |
| **STT / TTS** | reconnaissance vocale / synthèse vocale |
| **Token** | morceau de mot ; unité de comptage des modèles |
| **Triplet** | (question, bon passage, mauvais passage) pour l'entraînement |
| **Whisper** | modèle de reconnaissance vocale à poids ouverts |
