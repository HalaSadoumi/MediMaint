# Conversation vocale avec Maïa

La page **Conversation** permet de parler à l'assistant et d'entendre sa réponse, face à un avatar animé : Maïa. Dans la page **Assistant**, le bouton micro permet aussi de dicter une question, qu'on relit avant de l'envoyer.

## Utilisation

1. Ouvrir **Conversation** dans la barre de navigation.
2. Choisir l'équipement si besoin, puis toucher le **micro**. La première fois, le navigateur demande l'autorisation d'utiliser le micro.
3. Parler. L'enregistrement s'arrête tout seul après 1,4 seconde de silence, ou au second toucher du micro.
4. Maïa affiche ce qu'elle a compris, annonce les étapes (« Je cherche dans les manuels… »), puis lit la réponse et ses sources. La réponse complète s'affiche dessous, avec les sources cliquables.

Options :
- **Arrêter Maïa** : bouton rouge affiché pendant qu'elle parle. La touche Échap, ou un toucher sur l'avatar, font la même chose.
- **Mains libres** : Maïa se remet à écouter après chaque réponse, sauf si un ticket attend une décision.
- **Voix** : coupe ou active la lecture à voix haute.

## Historique de la page Conversation

La page a deux onglets :
- **En cours** : les échanges de la session. « Nouvelle conversation » vide l'écran, et les échanges restent dans l'historique.
- **Historique (N)** : tous vos échanges avec Maïa, regroupés par jour. Chaque ligne s'ouvre sur la réponse complète, avec ses sources, et un bouton **Réécouter** fait relire la réponse par Maïa. **Effacer l'historique** supprime définitivement vos échanges avec Maïa.

Cet historique est séparé de celui de l'Assistant. Le **Journal** montre tout, avec l'étiquette « Maïa » sur les échanges vocaux. Comme le reste, il est chiffré, visible par son seul auteur et effacé automatiquement après 30 jours.
- Le champ texte permet de poser la question au clavier dans un lieu bruyant ; la réponse est quand même lue.

## Les quatre états de l'avatar

| État | Ce qu'on voit |
|---|---|
| Repos | respiration lente, clignements des yeux |
| Écoute | les halos suivent le volume de la voix, le micro du casque passe au rouge |
| Réflexion | halo pointillé qui tourne, yeux qui balaient ; le texte suit les vraies étapes de l'agent |
| Parole | la bouche, un tracé d'ECG, s'ouvre à chaque mot prononcé ; halos violets |

## Fonctionnement

| Étape | Où | Technologie |
|---|---|---|
| Enregistrement et détection du silence | navigateur | MediaRecorder et Web Audio (`web/voice.js`) |
| Voix vers texte | serveur, puis Groq | Whisper `whisper-large-v3-turbo`, langue imposée : français (`medimaint/voice.py`, route `/voice/transcribe`) |
| Réponse | serveur | exactement le même agent que pour une question écrite : droits, recherche, vérification, approbation |
| Texte vers voix | navigateur | voix françaises du système (Windows : Hortense, Julie, Paul), sans réseau ni coût |

Telegram : un **message vocal** envoyé au bot passe par la même transcription, puis reçoit une réponse écrite.

## Sécurité et confidentialité

- L'audio est transcrit en mémoire chez Groq et n'est **jamais enregistré** par MediMaint. Le journal d'audit garde seulement la taille de l'enregistrement.
- Format, taille (10 Mo au plus) et quota (200 transcriptions par jour et par compte) sont vérifiés avant tout envoi.
- **Un ticket ne s'approuve jamais à la voix** : un « oui » mal compris créerait un ticket. Maïa demande de vérifier le bon de travail à l'écran.
- Le micro n'est autorisé que pour MediMaint (en-tête `Permissions-Policy`), et il est coupé dès qu'on quitte la page.
- La voix suit le même chemin que le texte, donc les mêmes protections contre l'injection.

## Vérification

Test de bout en bout avec un faux micro (Edge piloté par Playwright, phrase prononcée par la voix Windows Hortense) : Maïa se présente, écoute, transcrit « Le concentrateur ne délivre aucun débit. Que dois-je vérifier ? » mot pour mot, réfléchit, puis lit une réponse sourcée. Tests automatiques : `tests/test_voice.py`.

## Limites

- Navigateurs pris en charge : Edge, Chrome. Sans micro, le champ texte reste utilisable.
- La qualité de la voix dépend des voix installées ; les voix « naturelles » d'Edge sont choisies en priorité.
- Dans un atelier bruyant, la détection du silence peut couper trop tard : toucher le micro pour terminer.
