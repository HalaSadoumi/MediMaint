# Mettre en route Telegram

Le client utilise la Bot API officielle de Telegram. Il ne répond qu'aux comptes Telegram que vous autorisez, et chacun d'eux est relié à un compte MediMaint dont il reçoit exactement les droits.

Le bot va lui-même chercher ses messages chez Telegram (« long polling »). Aucun port n'est ouvert sur Internet et aucun tunnel n'est nécessaire : il fonctionne derrière le pare-feu de l'établissement, tant que `api.telegram.org` est joignable.

## Mise en route (5 minutes)

1. Dans Telegram, ouvrir une conversation avec **@BotFather**, envoyer `/newbot`, choisir un nom puis un identifiant se terminant par `bot`. BotFather renvoie un jeton.
2. Dans `.env`, renseigner :
   ```
   TELEGRAM_TOKEN=<jeton donné par BotFather>
   TELEGRAM_USERS=
   ```
3. Démarrer : `.\start.ps1 -Telegram`
4. Depuis votre compte Telegram, envoyer un message au bot. Il répond « Accès non autorisé » avec **votre identifiant Telegram** (un nombre).
5. Ajouter cet identifiant dans `.env`, relié au compte MediMaint voulu, par exemple :
   ```
   TELEGRAM_USERS=123456789:amina,987654321:leila
   ```
   Puis relancer `.\start.ps1 -Telegram`.

Ne jamais publier le jeton : il donne le contrôle du bot. En cas de fuite, `/revoke` dans BotFather en génère un nouveau.

## Utilisation

- **Question** : écrire le symptôme. Pour l'historique ou un ticket, commencer par l'identifiant de l'équipement :
  `CONC-AIRSEP aucun débit, prépare un ticket`
- **Photo** : envoyer la photo, avec une légende facultative.
- **Message vocal** : maintenir le micro de Telegram et parler. Le bot affiche ce qu'il a compris (« Compris : … »), puis répond par écrit.
- **Ticket** : le bot affiche le titre et la description complets, avec deux boutons **Approuver** et **Rejeter**. Seul le contenu affiché peut être approuvé ; pour le modifier, utiliser l'interface web.

## Sécurité

| Mesure | Effet |
|---|---|
| Liste blanche par identifiant numérique | Un inconnu n'obtient aucune réponse de l'assistant ; un pseudonyme changé ne contourne rien. |
| Jeton MediMaint de 5 minutes par message | L'API applique les mêmes droits que dans l'interface web (groupes, quotas, audit). |
| Empreinte du contenu gardée par le bot | Le bouton n'envoie que l'identifiant de l'échange ; l'approbation porte sur le texte affiché, et rien d'autre. Après un redémarrage du bot, une ancienne validation est refusée. |
| Texte brut, sans mise en forme | Un contenu reçu ne peut pas altérer l'affichage. |
| Jeton du bot absent des journaux | Les URL d'appel (qui le contiennent) ne sont pas journalisées. |

## Limites

- Les messages transitent par les serveurs de Telegram (chiffrement client-serveur, pas de bout en bout pour les bots) : n'y envoyer aucune donnée de patient.
- La modification du ticket n'est possible que dans l'interface web.
- Si le bot redémarre, les boutons déjà affichés ne valent plus : reposer la question.
