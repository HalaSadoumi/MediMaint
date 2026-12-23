"""Client WhatsApp (API officielle Cloud de Meta), réservé aux numéros de WHATSAPP_USERS.

Usage : uv run uvicorn medimaint.whatsapp:app --port 8020
Seul ce petit service est exposé sur Internet (tunnel HTTPS vers le port 8020) ; l'API reste locale.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from collections import OrderedDict
from functools import lru_cache

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response

from medimaint.agent.graph import principal_of
from medimaint.config import get_settings
from medimaint.security import issue_access_token

log = logging.getLogger("medimaint.whatsapp")
logging.getLogger("httpx").setLevel(logging.WARNING)        # pas de numéro ni d'identifiant dans les journaux
# Longueur maximale d'un message texte WhatsApp (4096 caractères) avec une marge : les réponses longues sont découpées.
TEXT_LIMIT = 4000
# Message d'aide renvoyé pour « aide », « bonjour »... ou pour un type de message non pris en charge.
HELP = ("Posez une question de maintenance ou envoyez une photo avec une légende.\n"
        "Pour l'historique ou un ticket, commencez par l'identifiant de l'équipement, par exemple :\n"
        "CONC-AIRSEP aucun débit, prépare un ticket")


def allowed_users() -> dict[str, str]:
    """« 212600000000:amina,212611111111:karim » -> {numéro: compte}."""
    # Découpe la liste « numéro:compte » ; seuls les chiffres du numéro sont gardés (on ignore +, espaces, tirets).
    pairs = (p.split(":", 1) for p in get_settings().whatsapp_users.split(",") if ":" in p)
    return {re.sub(r"\D", "", number): user.strip() for number, user in pairs}


# Met en forme la réponse pour WhatsApp (*gras*, _italique_) : réponse, observations, hypothèses, sources.
def format_result(result: dict, markup: bool = True) -> str:
    # markup=False : texte brut, sans les marqueurs *gras* et _italique_ de WhatsApp (utilisé par Telegram).
    b, i = ("*", "_") if markup else ("", "")
    r = result["response"]
    # La réponse d'abord, puis les blocs facultatifs, puis les sources, puis l'avertissement.
    lines = [r["answer"]]
    if r["clarification_question"]:
        lines.append(f"\n{r['clarification_question']}")
    for title, items in (("Observé sur la photo", r["visual_observations"]),
                         ("Hypothèses non confirmées", r["hypotheses"]), ("À vérifier", r["uncertainties"])):
        if items:
            lines.append(f"\n{b}{title}{b}\n" + "\n".join(f"- {x}" for x in items))
    if r["citations"]:
        lines.append(f"\n{b}Sources{b}\n" + "\n".join(f"- {c['document_id']}, page {c['page']}" for c in r["citations"]))
    return "\n".join(lines) + f"\n\n{i}{result['disclaimer']}{i}"


# Logique du client : deux clients HTTP injectés, l'un vers l'API Graph de Meta, l'autre vers l'API MediMaint.
# Les tests remplacent l'API de Meta par un faux transport (tests/test_whatsapp.py).
class WhatsApp:
    def __init__(self, meta: httpx.Client, api: httpx.Client) -> None:
        self.meta, self.api = meta, api
        # Identifiants des messages déjà traités (1000 derniers au plus).
        self.seen: OrderedDict[str, None] = OrderedDict()

    # ------------------------------------------------------------------- envoi
    def _send(self, to: str, body: dict) -> None:
        # Adresse d'envoi de l'API Graph : /<identifiant du numéro WhatsApp>/messages.
        path = f"{get_settings().whatsapp_phone_number_id}/messages"
        response = self.meta.post(path, json={"messaging_product": "whatsapp", "to": to, **body})
        if response.is_error:
            log.error("envoi refusé par Meta : HTTP %s", response.status_code)

    # Envoie un texte, découpé en morceaux de TEXT_LIMIT caractères.
    def text(self, to: str, text: str) -> None:
        # Découpe en morceaux de 4 000 caractères, envoyés l'un après l'autre.
        for i in range(0, len(text), TEXT_LIMIT):
            self._send(to, {"type": "text", "text": {"body": text[i:i + TEXT_LIMIT], "preview_url": False}})

    def ask_approval(self, to: str, result: dict) -> None:
        """Le contenu intégral est envoyé d'abord ; l'empreinte du texte affiché est dans le bouton."""
        a = result["response"]["proposed_action"]
        # Le contenu complet du ticket est envoyé AVANT les boutons : l'utilisateur approuve ce qu'il a lu.
        self.text(to, f"*Ticket à valider ({a['equipment_id']})*\nTitre : {a['title']}\n\n{a['description']}")
        # Boutons interactifs (titre de 20 caractères au plus). L'identifiant du bouton « Approuver » contient
        # l'empreinte du contenu affiché : l'API refusera l'approbation si le ticket a changé entre-temps.
        buttons = [{"type": "reply", "reply": {"id": f"approve:{result['run_id']}:{a['content_sha256']}",
                                               "title": "Approuver"}},
                   {"type": "reply", "reply": {"id": f"reject:{result['run_id']}", "title": "Rejeter"}}]
        self._send(to, {"type": "interactive", "interactive": {
            "type": "button", "body": {"text": "Créer ce ticket exactement comme affiché ci-dessus ? "
                                               "Pour le modifier, utilisez l'interface web."},
            "action": {"buttons": buttons}}})

    # Transmet à l'utilisateur la réponse de l'API : erreur, réponse de l'assistant ou issue d'une décision.
    def deliver(self, to: str, response: httpx.Response, decision: bool = False) -> None:
        if response.is_error:
            detail = response.json().get("detail")
            self.text(to, detail if isinstance(detail, str) else "Demande refusée.")
            return
        result = response.json()
        ticket = result.get("ticket")
        # Trois cas : nouvelle question (on envoie la réponse), ticket créé, ou ticket rejeté.
        if not decision:
            self.text(to, format_result(result))
        elif ticket:
            self.text(to, f"Ticket {ticket['id']} créé." if "id" in ticket else ticket["detail"])
        elif not result["awaiting_approval"]:
            self.text(to, "Ticket rejeté : rien n'a été créé.")
        if result["awaiting_approval"]:
            self.ask_approval(to, result)

    # --------------------------------------------------------------- réception
    # Jeton de 5 minutes au nom du compte MediMaint associé à ce numéro : l'API applique ses droits habituels.
    def _headers(self, sender: str) -> dict:
        token = issue_access_token(principal_of(allowed_users()[sender]), minutes=5)
        return {"Authorization": f"Bearer {token}"}

    # Télécharge une photo reçue : Meta donne d'abord une URL temporaire, puis le fichier lui-même.
    def _media(self, media_id: str) -> bytes:
        info = self.meta.get(media_id).raise_for_status().json()
        return self.meta.get(info["url"]).raise_for_status().content

    def first_time(self, message_id: str) -> bool:
        """Meta renvoie un message tant qu'il n'est pas acquitté : ne le traiter qu'une fois."""
        # Déjà vu : Meta renvoie le message s'il n'a pas reçu l'accusé de réception à temps.
        if message_id in self.seen:
            return False
        self.seen[message_id] = None
        # On ne garde que les 1 000 derniers identifiants (le plus ancien est oublié).
        if len(self.seen) > 1000:
            self.seen.popitem(last=False)
        return True

    # Point d'entrée d'un message reçu (exécuté en tâche de fond).
    def handle(self, message: dict) -> None:
        sender = message["from"]
        if sender not in allowed_users():
            log.warning("message d'un numéro non autorisé ignoré")
            return                      # aucune réponse : ne pas révéler le service
        try:
            self._dispatch(sender, message)
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.error("message non traité : %s", type(exc).__name__)
            self.text(sender, "Le traitement a échoué. Réessayez dans un instant.")

    def _dispatch(self, sender: str, message: dict) -> None:
        kind = message["type"]
        # Clic sur un bouton : son identifiant contient l'action, l'échange concerné et l'empreinte du contenu.
        if kind == "interactive":
            # « approve:<run_id>:<empreinte> » -> action, identifiant de l'échange, empreinte (absente pour « reject »).
            action, run, *digest = message["interactive"]["button_reply"]["id"].split(":")
            body = {"action": action} | ({"content_sha256": digest[0]} if digest else {})
            self.deliver(sender, self.api.post(f"/runs/{run}/decision", json=body, headers=self._headers(sender)),
                         decision=True)
            return
        # Autres types (audio, document, position...) : on renvoie l'aide.
        if kind not in ("text", "image"):
            self.text(sender, HELP)
            return
        # Texte du message, ou légende de la photo.
        text = (message["text"]["body"] if kind == "text" else message["image"].get("caption", "")).strip()
        if kind == "text" and text.lower() in ("aide", "bonjour", "salut", "help", "start"):
            self.text(sender, HELP)
            return
        # Photo sans légende : question par défaut.
        data = {"question": text or "Identifie cet équipement et indique les vérifications documentées utiles."}
        # Équipements que CE compte peut voir : un identifiant hors périmètre n'est pas reconnu.
        known = {e["id"] for e in self.api.get("/equipment", headers=self._headers(sender)).raise_for_status().json()}
        # Si le message commence par un identifiant d'équipement connu (ex. CONC-AIRSEP), il sert de contexte.
        first, _, rest = text.partition(" ")
        if first.upper() in known and rest.strip():
            data = {"question": rest.strip(), "equipment_id": first.upper()}
        files = {"photo": ("photo.jpg", self._media(message["image"]["id"]))} if kind == "image" else None
        self.deliver(sender, self.api.post("/ask", data=data, files=files, headers=self._headers(sender)))


# Client unique, créé au premier message.
@lru_cache
def get_client() -> WhatsApp:
    s = get_settings()
    # Client de l'API Graph de Meta, authentifié par le jeton WhatsApp ; client de l'API MediMaint locale (2 min max).
    meta = httpx.Client(base_url=f"https://graph.facebook.com/{s.whatsapp_api_version}/", timeout=30,
                        headers={"Authorization": f"Bearer {s.whatsapp_token.get_secret_value()}"})
    return WhatsApp(meta, httpx.Client(base_url=s.api_url, timeout=120))


# Pas de documentation publique : ce service est exposé sur Internet.
app = FastAPI(title="MediMaint WhatsApp", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/webhook")
def verify(request: Request) -> Response:
    """Vérification demandée par Meta à l'enregistrement du webhook."""
    # Meta envoie hub.mode, hub.verify_token et hub.challenge ; on renvoie le challenge si le jeton correspond.
    q, expected = request.query_params, get_settings().whatsapp_verify_token.get_secret_value()
    if expected and q.get("hub.mode") == "subscribe" and hmac.compare_digest(
            q.get("hub.verify_token", "").encode(), expected.encode()):
        return Response(q.get("hub.challenge", ""), media_type="text/plain")
    raise HTTPException(403)


@app.post("/webhook")
async def receive(request: Request, tasks: BackgroundTasks) -> dict:
    """Refuse tout message dont la signature HMAC n'a pas été produite avec le secret de l'application Meta."""
    # On garde le corps brut : la signature est calculée sur les octets exacts, avant tout décodage JSON.
    raw, secret = await request.body(), get_settings().whatsapp_app_secret.get_secret_value()
    # Meta signe le corps exact de la requête avec le secret de l'application : on recalcule et on compare
    # en temps constant. Un message forgé par un tiers est refusé.
    signature = request.headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not secret or not hmac.compare_digest(signature.encode(), expected.encode()):
        raise HTTPException(403)
    client = get_client()
    # Structure du webhook Meta : entry -> changes -> value -> messages.
    for entry in json.loads(raw).get("entry", []):
        for change in entry.get("changes", []):
            for message in change.get("value", {}).get("messages", []):
                if client.first_time(message["id"]):
                    tasks.add_task(client.handle, message)     # acquitter tout de suite, traiter ensuite
    return {"status": "ok"}
