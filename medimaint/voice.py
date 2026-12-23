"""Reconnaissance vocale : transforme un enregistrement de la voix du technicien en texte.

Le texte obtenu suit ensuite exactement le même chemin qu'une question tapée au clavier (droits, recherche,
vérification des preuves, approbation humaine) : la voix n'ouvre aucun accès supplémentaire.

Choix techniques :
- transcription par Whisper (modèle à poids ouverts d'OpenAI), exécuté chez Groq, le fournisseur déjà utilisé
  pour le reste du projet : rien à installer sur le PC (processeur seul, 8 Go de RAM) ;
- l'audio est traité en mémoire et n'est jamais écrit sur disque ni conservé ;
- la synthèse vocale (réponse lue à voix haute) se fait dans le navigateur, avec les voix du système : voir web/voice.js.
"""
from __future__ import annotations

import openai

from medimaint.config import get_settings

# Formats produits par les navigateurs (MediaRecorder : webm ou ogg avec Opus ; Safari : mp4) et par Telegram (ogg).
# Groq refuse les autres : on les écarte avant tout appel pour renvoyer un message clair.
AUDIO_TYPES = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/wav": "wav", "audio/x-wav": "wav",
               "audio/mpeg": "mp3", "audio/mp4": "mp4", "audio/m4a": "m4a", "video/webm": "webm"}


class VoiceUnavailable(RuntimeError):
    """Pas de clé Groq, quota atteint ou réseau indisponible : l'interface propose alors de taper la question."""


def extension_for(content_type: str | None) -> str | None:
    # « audio/webm;codecs=opus » -> « audio/webm » -> « webm ». None si le format n'est pas pris en charge.
    base = (content_type or "").split(";")[0].strip().lower()
    return AUDIO_TYPES.get(base)


def transcribe(audio: bytes, extension: str) -> str:
    """Renvoie le texte prononcé (en français), ou une chaîne vide si rien d'intelligible n'a été dit."""
    s = get_settings()
    if not s.groq_api_key:
        raise VoiceUnavailable("La reconnaissance vocale nécessite une clé GROQ_API_KEY.")
    # Groq expose une API compatible OpenAI : le client officiel openai suffit, en changeant l'adresse.
    client = openai.OpenAI(api_key=s.groq_api_key.get_secret_value(), base_url="https://api.groq.com/openai/v1",
                           timeout=30, max_retries=1)
    try:
        result = client.audio.transcriptions.create(
            model=s.stt_model,
            # Le nom de fichier ne sert qu'à indiquer le format à Groq ; aucun fichier n'est créé.
            file=(f"question.{extension}", audio),
            # Langue imposée : meilleure précision et pas de traduction automatique vers l'anglais.
            language="fr",
            # Vocabulaire du domaine donné à Whisper comme contexte : il reconnaît mieux ces termes techniques.
            prompt="Maintenance biomédicale : concentrateur d'oxygène, débitmètre, CPAP à bulles, aspirateur de "
                   "mucosités, oxymètre, photothérapie, table chauffante, glucomètre, ticket.",
            temperature=0,
        )
    except openai.RateLimitError as exc:
        raise VoiceUnavailable("Quota de reconnaissance vocale atteint : tapez votre question.") from exc
    except openai.APIError as exc:
        raise VoiceUnavailable("Reconnaissance vocale indisponible : tapez votre question.") from exc
    return (result.text or "").strip()
