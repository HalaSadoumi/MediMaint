"""WhatsApp avec un faux serveur Meta : signature, liste blanche, photo, approbation."""
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from corpus.download import PHOTO_DIR

NUMBER, SECRET = "212600000001", "secret-de-test"


@pytest.fixture
def whatsapp(api, monkeypatch):
    from medimaint import whatsapp as module
    from medimaint.config import get_settings
    for name, value in (("WHATSAPP_USERS", f"+{NUMBER}:amina"), ("WHATSAPP_APP_SECRET", SECRET),
                        ("WHATSAPP_VERIFY_TOKEN", "jeton"), ("WHATSAPP_PHONE_NUMBER_ID", "999")):
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    sent = []

    def meta(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={})
        if request.url.path.endswith("MEDIA1"):
            return httpx.Response(200, json={"url": "https://media.invalid/photo"})
        return httpx.Response(200, content=next(PHOTO_DIR.glob("*.jpg")).read_bytes())

    client = module.WhatsApp(httpx.Client(base_url="https://meta.invalid/v1/", transport=httpx.MockTransport(meta)), api)
    monkeypatch.setattr(module, "get_client", lambda: client)
    http, counter = TestClient(module.app), iter(range(1000))

    def push(body: dict, sender=NUMBER, secret=SECRET, message_id=None):
        message = {"from": sender, "id": message_id or f"m{next(counter)}", **body}
        raw = json.dumps({"entry": [{"changes": [{"value": {"messages": [message]}}]}]}).encode()
        signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return http.post("/webhook", content=raw, headers={"x-hub-signature-256": signature})

    return push, sent, http


def text(body):
    return {"type": "text", "text": {"body": body}}


def test_webhook_verification_and_signature(whatsapp):
    push, sent, http = whatsapp
    params = {"hub.mode": "subscribe", "hub.verify_token": "jeton", "hub.challenge": "123"}
    assert http.get("/webhook", params=params).text == "123"
    assert http.get("/webhook", params={**params, "hub.verify_token": "faux"}).status_code == 403
    assert push(text("Bonjour"), secret="mauvais").status_code == 403
    assert push(text("Bonjour"), sender="33600000000").status_code == 200 and sent == []


def test_question_is_answered_once(whatsapp, model):
    push, sent, _ = whatsapp
    for _ in range(2):
        push(text("Le concentrateur ne délivre aucun débit"), message_id="unique")
    assert len(sent) == 1 and "page 14" in sent[0]["text"]["body"]


def test_photo_is_forwarded(whatsapp, model):
    if not PHOTO_DIR.exists():
        pytest.skip("photos non téléchargées")
    push, sent, _ = whatsapp
    push({"type": "image", "image": {"id": "MEDIA1", "caption": "Que vérifier ?"}})
    assert model.calls[0] == "visual" and "appareil gris" in sent[0]["text"]["body"]


def test_ticket_needs_button_press(whatsapp, direct_mcp):
    push, sent, _ = whatsapp
    push(text("CONC-AIRSEP aucun débit, prépare un ticket"))
    assert "Contrôler le port de sortie." in sent[-2]["text"]["body"]
    buttons = sent[-1]["interactive"]["action"]["buttons"]
    assert all(len(b["reply"]["title"]) <= 20 and len(b["reply"]["id"]) <= 256 for b in buttons)
    assert not [c for c in direct_mcp if c[0] == "create_ticket"]
    push({"type": "interactive", "interactive": {"type": "button_reply", "button_reply": buttons[0]["reply"]}})
    assert [c for c in direct_mcp if c[0] == "create_ticket"] and "créé" in sent[-1]["text"]["body"]
