"""Telegram avec un faux serveur Telegram : liste blanche, réponse, photo, approbation par bouton."""
import json

import httpx
import pytest

from corpus.download import PHOTO_DIR

USER_ID, CHAT_ID = 111222333, 444555666


# Client Telegram branché sur l'API de test ; les appels à Telegram sont interceptés par un faux transport.
@pytest.fixture
def telegram(api, monkeypatch):
    from medimaint import telegram as module
    from medimaint.config import get_settings
    monkeypatch.setenv("TELEGRAM_USERS", f"{USER_ID}:amina")
    get_settings.cache_clear()
    sent, updates = [], []

    # Faux serveur de la Bot API : distribue les updates préparés, enregistre les envois, sert une vraie photo.
    def bot(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content or b"{}")
        if method == "getUpdates":
            batch = [u for u in updates if u["update_id"] >= payload["offset"]]
            return httpx.Response(200, json={"ok": True, "result": batch})
        if method == "getFile":
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/p.jpg"}})
        sent.append((method, payload))
        return httpx.Response(200, json={"ok": True, "result": {"username": "medimaint_test_bot"}})

    def files(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=next(PHOTO_DIR.glob("*.jpg")).read_bytes())

    client = module.Telegram(httpx.Client(base_url="https://tg.invalid/botX/", transport=httpx.MockTransport(bot)),
                             httpx.Client(base_url="https://tg.invalid/file/botX/", transport=httpx.MockTransport(files)),
                             api)

    # Ajoute un update (message ou clic) puis fait un tour de long polling.
    def push(update: dict) -> None:
        updates.append({"update_id": len(updates) + 1, **update})
        client.poll_once(wait=0)

    return push, sent, client


def message(text=None, sender=USER_ID, **extra):
    # Message entrant au format de la Bot API.
    return {"message": {"from": {"id": sender}, "chat": {"id": CHAT_ID}, **({"text": text} if text else {}), **extra}}


def texts(sent):
    return [p["text"] for m, p in sent if m == "sendMessage"]


# Un compte non autorisé ne reçoit que son identifiant, aucune réponse de l'assistant.
def test_unknown_user_gets_only_his_id(telegram, model):
    push, sent, _ = telegram
    push(message("Le concentrateur ne délivre aucun débit", sender=999))
    assert texts(sent) == [texts(sent)[0]] and "999" in texts(sent)[0] and model.calls == []


# Une question autorisée reçoit la réponse sourcée, et chaque update n'est traité qu'une fois.
def test_question_is_answered_once(telegram, model):
    push, sent, client = telegram
    push(message("Le concentrateur ne délivre aucun débit"))
    client.poll_once(wait=0)                    # nouveau tour : l'offset empêche de retraiter le même update
    answers = [t for t in texts(sent) if "page 14" in t]
    assert len(answers) == 1 and "*" not in answers[0]


# Une photo est téléchargée chez Telegram puis transmise à l'assistant.
def test_photo_is_forwarded(telegram, model):
    push, _, _ = telegram
    push(message(photo=[{"file_id": "petite"}, {"file_id": "grande"}], caption="Que vérifier ?"))
    assert "visual" in model.calls


# Le ticket n'est créé qu'après un clic sur « Approuver », et l'empreinte vient du contenu affiché.
def test_ticket_needs_button_press(telegram, direct_mcp):
    push, sent, _ = telegram
    push(message("CONC-AIRSEP aucun débit, prépare un ticket"))
    keyboards = [p["reply_markup"] for m, p in sent if m == "sendMessage" and "reply_markup" in p]
    assert keyboards and not [c for c in direct_mcp if c[0] == "create_ticket"]
    approve = keyboards[-1]["inline_keyboard"][0][0]["callback_data"]
    push({"callback_query": {"id": "q1", "from": {"id": USER_ID}, "data": approve,
                             "message": {"chat": {"id": CHAT_ID}}}})
    assert len([c for c in direct_mcp if c[0] == "create_ticket"]) == 1
    assert any(t.startswith("Ticket TCK-") for t in texts(sent))


# Un clic sur un bouton dont le contenu n'est plus connu du bot n'approuve rien.
def test_unknown_approval_is_refused(telegram, direct_mcp):
    push, sent, _ = telegram
    push({"callback_query": {"id": "q2", "from": {"id": USER_ID}, "data": "a:" + "0" * 32,
                             "message": {"chat": {"id": CHAT_ID}}}})
    assert not [c for c in direct_mcp if c[0] == "create_ticket"] and "expiré" in texts(sent)[-1]
