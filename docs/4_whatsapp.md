# Mettre en route WhatsApp

Le client utilise l'API officielle WhatsApp Cloud de Meta. Il ne répond qu'aux numéros que vous autorisez.

**Réseau** : un pare-feu qui bloque Facebook (écoles, entreprises) bloque aussi cette API. Utiliser un réseau domestique ou un partage de connexion.

1. Sur https://developers.facebook.com, créer une application de type Business et ajouter le produit WhatsApp. Meta fournit un numéro de test gratuit.
2. Dans « API Setup », ajouter votre numéro comme destinataire de test, puis copier dans `.env` :

   | Variable | Où la trouver |
   |---|---|
   | `WHATSAPP_TOKEN` | jeton d'accès (le jeton temporaire expire vite ; en créer un de type « System user » pour la soutenance) |
   | `WHATSAPP_PHONE_NUMBER_ID` | identifiant du numéro de test, différent du numéro lui-même |
   | `WHATSAPP_APP_SECRET` | App settings > Basic > App secret |
   | `WHATSAPP_API_VERSION` | version visible dans l'exemple de requête, par exemple `v23.0` |
   | `WHATSAPP_USERS` | `2126XXXXXXXX:amina` (indicatif du pays, sans `+` ni espace) |
   | `WHATSAPP_VERIFY_TOKEN` | déjà généré par `scripts.setup` |

3. Démarrer : `.\start.ps1 -WhatsApp`
4. Exposer uniquement le port 8020 en HTTPS, par exemple avec `cloudflared tunnel --url http://127.0.0.1:8020`.
5. Dans « Configuration > Webhook », saisir `https://<adresse du tunnel>/webhook` et la valeur de `WHATSAPP_VERIFY_TOKEN`, puis s'abonner au champ `messages`.
6. Envoyer « Bonjour » au numéro de test.

Exemples : `Le concentrateur fait un bruit de claquement` ; une photo avec légende ; `CONC-AIRSEP aucun débit, prépare un ticket`, puis le bouton Approuver.

**Confidentialité** : les messages transitent par Meta et le modèle par Groq. Ne jamais envoyer de photo ni de donnée de patient.
