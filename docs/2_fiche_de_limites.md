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
- **Évaluation** : questions annotées par une seule source, à faire relire par un technicien biomédical. La stratégie de recherche a été mise au point sur ces mêmes questions, donc les scores de recherche sont optimistes.

## Conditions d'utilisation
- Usage non commercial (licences CC BY-NC-SA et CC BY-NC-ND).
- La licence des aides-mémoire NEST360 n'est pas indiquée dans les fichiers : ils sont utilisés localement et ne sont pas redistribués. Demander confirmation à NEST360 avant toute diffusion.
- Avant un usage réel : HTTPS, gestion des comptes, hébergement conforme et validation par le service biomédical.
