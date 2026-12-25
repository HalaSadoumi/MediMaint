# Fiche de limites

## Usages autorisés
- Retrouver une procédure, une périodicité, une valeur ou une figure dans le corpus.
- Préparer un ticket relu et approuvé par un humain.
- Formation et démonstration.

## Usages interdits
- Décision clinique ou réglage pour un patient.
- Neutralisation d'une alarme ou d'une sécurité.
- Remise en service sans contrôle par un technicien habilité.
- Envoi de données de patients : questions, photos et extraits sont transmis à Groq.

## Limites connues
- **Corpus** : 12 types d'équipements. Les modules NEST360 sont génériques ; le manuel du fabricant prévaut toujours.
- **Langue** : la plupart des sources sont en anglais. La réponse est une traduction automatique ; NEST360 n'en est pas responsable et l'édition anglaise fait foi.
- **Contradictions réelles** : les documents divergent parfois. Pour un concentrateur, le module indique un débit cumulé de 8 L/min au plus, l'aide-mémoire AirSep 10 L/min.
- **Photos** : un voyant ou une ressemblance ne suffit pas à établir une panne.
- **Historique** : les rapports FDA portent sur des appareils comparables, pas sur le vôtre. Ils sont déclaratifs et n'établissent ni cause ni fréquence.
- **Vérification automatique** : elle est faite par un modèle et peut se tromper. Ouvrir la page citée.
- **Modèle distant** : qwen3.8-27b est en « preview » chez Groq et peut être retiré. Le nom se change dans `.env`.
- **Temps de réponse** : médiane d'environ 9 s, mais les questions sur une figure ou une photo prennent 30 à 40 s (95ᵉ centile ≈ 38 s, objectif 30 s non tenu). Cause principale mesurée : la limite gratuite de Groq (8 000 tokens par minute) impose des attentes entre les appels.
- **Quota du fournisseur** : avec la clé gratuite, le modèle de réponse est limité à 200 000 tokens par jour, soit environ 40 à 50 questions avec figures ; au-delà, l'assistant passe en mode dégradé (passages listés, sans rédaction). Un usage réel demande un palier payant.
- **Figures** : le modèle cite parfois le texte plutôt que la figure demandée ; une reprise est alors demandée automatiquement, sans garantie de succès.
- **Abstentions prudentes** : il arrive que l'assistant s'abstienne alors que l'information existe dans le corpus (préférable à une réponse inventée, mais à signaler).
- **Traçage LangSmith** : facultatif. Activé, il envoie questions, extraits, réponses et photos à LangSmith ; `LANGSMITH_HIDE_CONTENT=true` limite l'envoi à la structure et aux durées.
- **Telegram** : les messages transitent par les serveurs de Telegram (pas de chiffrement de bout en bout pour les bots) ; la modification d'un ticket n'est possible que dans l'interface web.
- **Voix** : l'audio est transcrit par Groq (Whisper) sans être conservé ; la réponse est lue par les voix du navigateur. Un ticket ne s'approuve jamais à la voix. Dans un lieu bruyant, préférer le clavier.
- **Déploiement Docker** : testé de bout en bout sur le PC de 8 Go (PostgreSQL, Qdrant serveur, MinIO, MCP, API). La pile occupe environ 2,3 Go dans la machine virtuelle de Docker, ce qui sature la mémoire du PC : la première question après le démarrage est lente (jusqu'à 100 s, réponse alors en mode dégradé), les suivantes répondent en 15 à 35 s. 12 Go ou plus sont conseillés. L'image MinIO utilisée est une version archivée (Bitnami), MinIO ne publiant plus ses images sur Docker Hub. Le mode local (`start.ps1`) est le mode de travail habituel du projet.
- **Évaluation** : questions annotées par une seule source, à faire relire par un technicien biomédical. La stratégie de recherche a été mise au point sur ces mêmes questions, donc les scores de recherche sont optimistes.

## Conditions d'utilisation
- Usage non commercial (licences CC BY-NC-SA et CC BY-NC-ND).
- La licence des aides-mémoire NEST360 n'est pas indiquée dans les fichiers : ils sont utilisés localement et ne sont pas redistribués. Demander confirmation à NEST360 avant toute diffusion.
- Avant un usage réel : HTTPS, gestion des comptes, hébergement conforme et validation par le service biomédical.
