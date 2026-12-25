"""Voix : transcription contrôlée (format, taille, quota) et messages vocaux Telegram, sans appel réel à Groq."""
# Le fixture « heard » remplace la transcription réelle (Groq Whisper) par un texte fixe.
import pytest


@pytest.fixture
def heard(monkeypatch):
    # Remplace Whisper par une fausse transcription ; `calls` garde ce qui aurait été envoyé à Groq.
    from medimaint import voice
    calls = []

    def fake(audio, extension):
        calls.append((len(audio), extension))
        return "Le concentrateur ne délivre aucun débit, que vérifier ?"

    monkeypatch.setattr(voice, "transcribe", fake)
    return calls


def upload(api, user="amina", data=b"x" * 5000, kind="audio/webm;codecs=opus"):
    return api.post("/voice/transcribe", files={"audio": ("voix.webm", data, kind)}, headers=api.login(user))


# Un enregistrement valide est transcrit, et la tentative est tracée dans le journal d'audit (sans le contenu).
def test_transcription_returns_text_and_is_audited(api, heard):
    from sqlalchemy import select

    from medimaint.db import AuditEvent, session
    response = upload(api)
    assert response.status_code == 200 and "débit" in response.json()["text"] and heard == [(5000, "webm")]
    with session() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "voice")).target == "5000 octets"


# Format inconnu, fichier vide, fichier trop gros ou utilisateur non connecté : refusés avant tout appel à Groq.
def test_invalid_audio_is_refused_before_any_call(api, heard, monkeypatch):
    from medimaint.config import get_settings
    assert upload(api, kind="application/pdf").status_code == 415
    assert upload(api, data=b"x" * 10).status_code == 422
    monkeypatch.setattr(get_settings(), "max_audio_bytes", 4000)
    assert upload(api).status_code == 413
    assert api.post("/voice/transcribe", files={"audio": ("v.webm", b"x" * 5000, "audio/webm")}).status_code == 401
    assert heard == []


# Le quota quotidien de transcriptions est appliqué par compte.
def test_voice_quota(api, heard, monkeypatch):
    from medimaint.config import get_settings
    monkeypatch.setattr(get_settings(), "daily_voice_per_user", 1)
    assert upload(api).status_code == 200
    assert upload(api).status_code == 429


# Fournisseur indisponible : message clair (503) qui invite à taper la question.
def test_voice_unavailable_gives_clear_message(api, monkeypatch):
    from medimaint import voice

    def down(audio, extension):
        raise voice.VoiceUnavailable("Reconnaissance vocale indisponible : tapez votre question.")

    monkeypatch.setattr(voice, "transcribe", down)
    response = upload(api)
    assert response.status_code == 503 and "tapez" in response.json()["detail"]


# Telegram : un message vocal est transcrit, l'utilisateur voit ce qui a été compris, puis reçoit la réponse sourcée.
def test_telegram_voice_message(telegram, heard, model):
    push, sent, _ = telegram
    push({"message": {"from": {"id": 111222333}, "chat": {"id": 444555666}, "voice": {"file_id": "vocal1"}}})
    texts = [p["text"] for m, p in sent if m == "sendMessage"]
    assert texts[0].startswith("Compris :") and any("page 14" in t for t in texts) and heard


# Chaque page a son propre historique : les échanges avec Maïa sont rangés à part, et effaçables par leur auteur.
def test_conversation_history_is_separate_and_erasable(api):
    amina = api.login("amina")
    q = "Le concentrateur ne délivre aucun débit, que vérifier ?"
    api.post("/ask/stream", data={"question": q}, headers=amina).read()                          # page Assistant
    api.post("/ask/stream", data={"question": q, "channel": "conversation"}, headers=amina).read()   # page Conversation
    assert api.post("/ask/stream", data={"question": q, "channel": "autre"}, headers=amina).status_code == 422
    voice = api.get("/conversations?channel=conversation", headers=amina).json()
    assert len(voice) == 1 and voice[0]["channel"] == "conversation"
    assert len(api.get("/conversations", headers=amina).json()) == 2                 # le Journal montre tout
    assert api.get("/conversations?channel=conversation", headers=api.login("leila")).json() == []
    assert api.delete("/conversations?channel=conversation", headers=amina).json() == {"deleted": 1}
    remaining = api.get("/conversations", headers=amina).json()
    assert [r["channel"] for r in remaining] == ["assistant"]
