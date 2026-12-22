# Explorer le serveur MCP avec MCP Inspector

[MCP Inspector](https://github.com/modelcontextprotocol/inspector) est l'outil officiel pour tester un serveur MCP à la main : il liste les outils et permet de les appeler avec ses propres arguments. Il montre que les contrôles sont faits par le serveur lui-même, et pas seulement par l'agent.

Prérequis : Node.js 18 ou plus, et MediMaint démarré (`.\start.ps1`, serveur MCP sur le port 8766).

## 1. Obtenir un jeton

Chaque appel au serveur exige un jeton signé au nom d'un compte de démonstration :

```powershell
uv run python -m scripts.mcp_token amina
```

Le script affiche l'adresse du serveur, le nom de l'en-tête (`Authorization`) et sa valeur (`Bearer ...`), valable 60 minutes.

## 2. Ouvrir l'Inspector

```powershell
npx @modelcontextprotocol/inspector
```

Dans la page qui s'ouvre :
- **Transport Type** : `Streamable HTTP`
- **URL** : `http://127.0.0.1:8766/mcp`
- **Authentication** : en-tête `Authorization`, valeur `Bearer <jeton>`
- **Connect**, puis onglet **Tools** > **List Tools**.

Les trois outils apparaissent : `get_equipment_history`, `get_open_tickets`, `create_ticket`.

Variante sans navigateur (utilisée pour vérifier cette documentation) :

```powershell
npx @modelcontextprotocol/inspector --cli http://127.0.0.1:8766/mcp --transport http `
  --header "Authorization: Bearer <jeton>" --method tools/list
```

## 3. Démonstrations

| Essai | Résultat attendu (vérifié) |
|---|---|
| `get_equipment_history` avec `CONC-AIRSEP`, jeton d'**amina** | rapports FDA réels (ex. 3004972304-2017-00011) |
| Même appel avec un jeton de **karim** (néonatalogie) | « Équipement inconnu ou non autorisé. » |
| `create_ticket` avec `approval_token = faux` | « Approbation humaine absente, invalide ou expirée. » |
| `create_ticket` avec un vrai jeton d'approbation (voir ci-dessous) | ticket créé (`status: created`) |
| Le même appel une seconde fois | `status: already_created` : pas de doublon |
| Le même jeton avec un titre modifié d'un seul caractère | « Le contenu du ticket a changé depuis son approbation. » |

Pour obtenir un vrai jeton d'approbation lié à un contenu précis :

```powershell
uv run python -m scripts.mcp_token amina --approve CONC-AIRSEP "Test Inspector" "Vérification du débit"
```

Recopier exactement les trois valeurs affichées et le jeton dans les arguments de `create_ticket`. Ce ticket est réellement créé dans la base de démonstration (visible dans la page Parc).

## Sécurité

Les jetons sont signés avec les secrets du fichier `.env` : ils ne fonctionnent que sur cette installation et expirent (60 minutes pour l'accès, 10 minutes pour l'approbation). Ne pas les partager.
