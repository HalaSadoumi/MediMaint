"""Client Telegram (Bot API officielle), réservé aux comptes Telegram listés dans TELEGRAM_USERS.

Usage : uv run python -m medimaint.telegram      (ou .\\start.ps1 -Telegram)
Le bot va chercher lui-même ses messages chez Telegram (« long polling ») : aucun port n'est exposé sur Internet,
aucun tunnel n'est nécessaire. L'API MediMaint reste locale ; le bot l'appelle comme le ferait l'interface web.
"""
# ============================================================================================
# FONCTIONNEMENT GÉNÉRAL
#   1. Le bot demande sans cesse à Telegram « as-tu de nouveaux messages pour moi ? » (getUpdates).
#   2. Pour chaque message reçu, il vérifie que l'expéditeur est dans la liste blanche TELEGRAM_USERS.
#   3. Il fabrique un jeton de connexion au nom du compte MediMaint associé (amina, karim, leila...)
#      et appelle l'API MediMaint (/ask) exactement comme le fait l'interface web.
#   4. Il renvoie la réponse mise en forme ; si un ticket est proposé, il affiche les boutons Approuver / Rejeter.
# Le bot n'a donc AUCUN droit particulier : il agit au nom d'un compte, avec les droits de ce compte.
#
# POURQUOI LE « LONG POLLING » PLUTÔT QU'UN WEBHOOK ?
# Avec un webhook, Telegram appellerait notre PC depuis Internet : il faudrait une adresse publique, un
# certificat HTTPS et ouvrir un port. Avec le long polling, c'est nous qui appelons Telegram : rien à exposer.
# ============================================================================================
from __future__ import annotations

import logging
import re
import time
from functools import lru_cache

# httpx : client HTTP moderne (équivalent de requests), utilisé pour parler à Telegram et à l'API MediMaint.
import httpx

# principal_of(compte) : construit l'identité (rôle, groupes) d'un compte MediMaint à partir de la base.
from medimaint.agent.graph import principal_of
from medimaint.config import get_settings
from medimaint.security import issue_access_token

# Journal du bot (affiché dans le terminal de start.ps1).
log = logging.getLogger("medimaint.telegram")
# L'URL des appels contient le jeton du bot : httpx ne doit pas la journaliser.
logging.getLogger("httpx").setLevel(logging.WARNING)
# Un message Telegram fait 4096 caractères au plus : les réponses longues sont découpées.
TEXT_LIMIT = 4000
# Message d'aide renvoyé pour « /start », « bonjour »... ou pour un type de message non pris en charge.
HELP = ("Posez une question de maintenance ou envoyez une photo avec une légende.\n"
        "Pour l'historique ou un ticket, commencez par l'identifiant de l'équipement, par exemple :\n"
        "CONC-AIRSEP aucun débit, prépare un ticket")


# Met en forme la réponse de l'agent en texte brut (Telegram n'interprète pas le Markdown sans parse_mode) :
# la réponse, puis les blocs facultatifs (photo, hypothèses, incertitudes), les sources et l'avertissement.
def format_result(result: dict) -> str:
    # result = JSON renvoyé par l'API /ask ; result["response"] suit le schéma AssistantResponse (schemas.py).
    r = result["response"]
    # Texte brut : les marques de gras « ** » s'afficheraient telles quelles dans Telegram.
    lines = [r["answer"].replace("**", "")]
    # Question de clarification posée par l'agent quand la demande est ambiguë.
    if r["clarification_question"]:
        lines.append(f"\n{r['clarification_question']}")
    # Blocs affichés seulement s'ils contiennent quelque chose.
    for title, items in (("Observé sur la photo", r["visual_observations"]),
                         ("Hypothèses non confirmées", r["hypotheses"]), ("À vérifier", r["uncertainties"])):
        if items:
            lines.append(f"\n{title}\n" + "\n".join(f"- {x}" for x in items))
    # Sources : document et page de chaque passage cité, pour que le technicien puisse vérifier.
    if r["citations"]:
        lines.append("\nSources\n" + "\n".join(f"- {c['document_id']}, page {c['page']}" for c in r["citations"]))
    # L'avertissement (aide documentaire, vérification par un technicien habilité) termine toujours le message.
    return "\n".join(lines) + f"\n\n{result['disclaimer']}"


def allowed_users() -> dict[int, str]:
    """« 123456789:amina,987654321:leila » -> {identifiant Telegram: compte MediMaint}."""
    # On utilise l'identifiant numérique (stable, attribué par Telegram) et non le pseudonyme, modifiable.
    # Exemple : « 9205903606:leila » -> paire ("9205903606", "leila").
    pairs = (p.split(":", 1) for p in get_settings().telegram_users.split(",") if ":" in p)
    # re.sub(r"\D", "", ...) supprime tout ce qui n'est pas un chiffre (espaces, « + »...).
    return {int(re.sub(r"\D", "", user_id)): account.strip() for user_id, account in pairs if re.sub(r"\D", "", user_id)}


# Une instance de cette classe = le bot en fonctionnement.
class Telegram:
    # Trois clients HTTP injectés : l'API du bot, le téléchargement des fichiers et l'API MediMaint.
    # Les tests remplacent les deux premiers par un faux serveur Telegram (tests/test_telegram.py).
    # « Injection de dépendances » : les clients HTTP sont fournis de l'extérieur au lieu d'être créés ici,
    # ce qui permet aux tests de les remplacer par des faux.
    def __init__(self, bot: httpx.Client, files: httpx.Client, api: httpx.Client) -> None:
        self.bot, self.files, self.api = bot, files, api
        self.offset = 0                         # prochain update à demander : Telegram oublie les précédents
        self.shown: dict[str, str] = {}         # run_id -> empreinte du ticket affiché avec les boutons

    # ------------------------------------------------------------------- envoi
    def call(self, method: str, **payload) -> dict:
        # Appel d'une méthode de la Bot API (sendMessage, getUpdates...) ; renvoie le champ « result ».
        response = self.bot.post(method, json=payload)
        # response.content vide -> pas de JSON à lire : on prend un dictionnaire vide.
        data = response.json() if response.content else {}
        if response.is_error or not data.get("ok"):
            log.error("Telegram a refusé %s : HTTP %s", method, response.status_code)
            return {}
        return data["result"]

    def text(self, chat: int, text: str, **extra) -> None:
        # Texte brut (pas de mise en forme Markdown : un caractère spécial dans la réponse ferait échouer l'envoi).
        # Découpe le texte en morceaux de 4000 caractères (Telegram refuse les messages trop longs).
        # « or [""] » : un texte vide donne quand même un message (vide) plutôt qu'aucun.
        chunks = [text[i:i + TEXT_LIMIT] for i in range(0, len(text), TEXT_LIMIT)] or [""]
        for n, chunk in enumerate(chunks):
            # Les boutons éventuels (extra) ne sont joints qu'au dernier morceau.
            self.call("sendMessage", chat_id=chat, text=chunk, disable_web_page_preview=True,
                      **(extra if n == len(chunks) - 1 else {}))

    def ask_approval(self, chat: int, result: dict) -> None:
        """Le contenu intégral est envoyé avec les boutons ; l'empreinte affichée est gardée côté bot."""
        a = result["response"]["proposed_action"]
        # callback_data est limité à 64 octets : on n'y met que l'action et l'identifiant de l'échange.
        # L'empreinte du contenu montré reste ici ; c'est elle qui sera approuvée, et rien d'autre.
        self.shown[result["run_id"]] = a["content_sha256"]
        # inline_keyboard : boutons affichés sous le message ; un clic renvoie callback_data au bot.
        keyboard = {"inline_keyboard": [[{"text": "Approuver", "callback_data": f"a:{result['run_id']}"},
                                         {"text": "Rejeter", "callback_data": f"r:{result['run_id']}"}]]}
        self.text(chat, f"Ticket à valider ({a['equipment_id']})\nTitre : {a['title']}\n\n{a['description']}\n\n"
                        "Créer ce ticket exactement comme affiché ? Pour le modifier, utilisez l'interface web.",
                  reply_markup=keyboard)

    def deliver(self, chat: int, response: httpx.Response, decision: bool = False) -> None:
        # Transmet la réponse de l'API : erreur, réponse de l'assistant ou issue d'une décision.
        # is_error : vrai pour un code HTTP 4xx ou 5xx (refus d'accès, quota atteint, erreur serveur...).
        if response.is_error:
            # L'API renvoie ses erreurs sous la forme {"detail": "message lisible"}.
            detail = response.json().get("detail")
            self.text(chat, detail if isinstance(detail, str) else "Demande refusée.")
            return
        result = response.json()
        ticket = result.get("ticket")
        # Cas 1 : réponse à une question.
        if not decision:
            self.text(chat, format_result(result))
        # Cas 2 : décision d'approbation qui a abouti à un ticket (créé, ou déjà existant).
        elif ticket:
            self.text(chat, f"Ticket {ticket['id']} créé." if "id" in ticket else ticket["detail"])
        # Cas 3 : décision de rejet.
        elif not result["awaiting_approval"]:
            self.text(chat, "Ticket rejeté : rien n'a été créé.")
        # Dans tous les cas, si un ticket attend encore une validation, on (ré)affiche les boutons.
        if result["awaiting_approval"]:
            self.ask_approval(chat, result)

    # --------------------------------------------------------------- réception
    def _headers(self, user_id: int) -> dict:
        # Jeton de 5 minutes au nom du compte MediMaint associé : l'API applique ses droits habituels.
        # allowed_users()[user_id] -> nom du compte MediMaint ; principal_of(...) -> identité avec rôle et groupes.
        token = issue_access_token(principal_of(allowed_users()[user_id]), minutes=5)
        return {"Authorization": f"Bearer {token}"}

    def _photo(self, file_id: str) -> bytes:
        # Telegram donne d'abord le chemin du fichier (getFile), puis on le télécharge.
        path = self.call("getFile", file_id=file_id)["file_path"]
        # raise_for_status() : lève une erreur si le téléchargement a échoué ; .content = octets du fichier.
        return self.files.get(path).raise_for_status().content

    def handle(self, update: dict) -> None:
        # Point d'entrée d'un update : message (texte ou photo) ou clic sur un bouton.
        query = update.get("callback_query")
        message = update.get("message")
        # Un « update » Telegram contient soit « message », soit « callback_query » (clic sur un bouton).
        sender = (query or message or {}).get("from", {}).get("id")
        # On retrouve la conversation (chat) où répondre, selon le type d'update.
        chat = (query["message"]["chat"]["id"] if query else (message or {}).get("chat", {}).get("id"))
        if sender is None or chat is None:
            return
        if sender not in allowed_users():
            # L'identifiant est renvoyé pour que l'administrateur puisse l'ajouter à TELEGRAM_USERS.
            log.warning("message d'un compte Telegram non autorisé ignoré")
            if message:
                self.text(chat, f"Accès non autorisé. Votre identifiant Telegram est {sender} : transmettez-le "
                                "au responsable de MediMaint.")
            return
        try:
            if query:
                self._decision(sender, chat, query)
            else:
                self._message(sender, chat, message)
        # Erreurs prévisibles (réseau, champ manquant...) : on prévient l'utilisateur au lieu de faire planter le bot.
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.error("message non traité : %s", type(exc).__name__)
            self.text(chat, "Le traitement a échoué. Réessayez dans un instant.")

    def _decision(self, sender: int, chat: int, query: dict) -> None:
        # Clic sur « Approuver » ou « Rejeter ». answerCallbackQuery arrête l'indicateur de chargement du bouton.
        self.call("answerCallbackQuery", callback_query_id=query["id"])
        # data = « a:<run_id> » (approuver) ou « r:<run_id> » (rejeter) ; partition(":") sépare les deux.
        action, _, run = query.get("data", "").partition(":")
        if action == "a":
            digest = self.shown.get(run)
            if digest is None:
                # Bot redémarré entre-temps : on ne sait plus quel contenu a été montré, donc on n'approuve rien.
                self.text(chat, "Cette validation a expiré. Reposez la question ou utilisez l'interface web.")
                return
            # On envoie l'empreinte du contenu MONTRÉ : l'API vérifie qu'elle correspond au brouillon en attente.
            body = {"action": "approve", "content_sha256": digest}
        elif action == "r":
            body = {"action": "reject"}
        else:
            return
        # Route de l'API qui reprend l'agent LangGraph en pause (await_approval) avec la décision de l'utilisateur.
        response = self.api.post(f"/runs/{run}/decision", json=body, headers=self._headers(sender))
        if not response.is_error and not response.json()["awaiting_approval"]:
            self.shown.pop(run, None)           # décision finale : l'empreinte n'est plus utile
        self.deliver(chat, response, decision=True)

    def _message(self, sender: int, chat: int, message: dict) -> None:
        # Question en texte, ou photo avec légende facultative.
        photos = message.get("photo") or []
        # Le texte d'une photo s'appelle « caption » (légende) chez Telegram.
        text = (message.get("text") or message.get("caption") or "").strip()
        if message.get("voice"):
            # Message vocal (ogg/Opus) : transcrit par la même route que l'interface web, puis traité comme du texte.
            audio = self._photo(message["voice"]["file_id"])           # même téléchargement que pour une photo
            heard = self.api.post("/voice/transcribe", files={"audio": ("voix.ogg", audio, "audio/ogg")},
                                  headers=self._headers(sender))
            if heard.is_error:
                self.deliver(chat, heard)
                return
            text = heard.json()["text"].strip()
            if not text:
                self.text(chat, "Je n'ai pas compris le message vocal. Pouvez-vous répéter ou écrire la question ?")
                return
            self.text(chat, f"Compris : « {text} »")       # l'utilisateur voit ce qui a été entendu avant la réponse
        if not text and not photos:
            self.text(chat, HELP)
            return
        if text.lower().lstrip("/") in ("start", "aide", "help", "bonjour", "salut"):
            self.text(chat, HELP)
            return
        # Photo sans légende : question par défaut, pour identifier l'appareil et proposer des vérifications.
        data = {"question": text or "Identifie cet équipement et indique les vérifications documentées utiles."}
        # Si le message commence par un identifiant d'équipement autorisé (ex. CONC-AIRSEP), il sert de contexte.
        # Liste des équipements que CE compte a le droit de voir (route /equipment de l'API).
        known = {e["id"] for e in self.api.get("/equipment", headers=self._headers(sender)).raise_for_status().json()}
        # partition(" ") coupe au premier espace : « CONC-AIRSEP aucun débit » -> ("CONC-AIRSEP", " ", "aucun débit").
        first, _, rest = text.partition(" ")
        if first.upper() in known and rest.strip():
            data = {"question": rest.strip(), "equipment_id": first.upper()}
        # Telegram envoie plusieurs tailles de la même photo : la dernière est la plus grande.
        files = {"photo": ("photo.jpg", self._photo(photos[-1]["file_id"]))} if photos else None
        self.call("sendChatAction", chat_id=chat, action="typing")      # affiche « en train d'écrire… »
        self.deliver(chat, self.api.post("/ask", data=data, files=files, headers=self._headers(sender)))

    def poll_once(self, wait: int = 25) -> int:
        # Long polling : Telegram garde la requête ouverte jusqu'à `wait` secondes, ou répond dès qu'un message arrive.
        # offset = dernier update traité + 1 : chaque message n'est reçu qu'une fois.
        updates = self.call("getUpdates", offset=self.offset, timeout=wait,
                            allowed_updates=["message", "callback_query"]) or []
        for update in updates:
            # On avance l'offset AVANT de traiter : un message qui ferait échouer le traitement ne bloque pas les suivants.
            self.offset = update["update_id"] + 1
            self.handle(update)
        return len(updates)


# Un seul bot par processus.
@lru_cache
def get_client() -> Telegram:
    s = get_settings()
    token = s.telegram_token.get_secret_value()
    if not token:
        raise SystemExit("TELEGRAM_TOKEN absent : voir docs/5_telegram.md.")
    # Délai de 40 s : supérieur à l'attente du long polling (25 s). L'API MediMaint peut prendre jusqu'à 2 min.
    # L'adresse de la Bot API contient le jeton du bot : c'est pourquoi les journaux httpx sont réduits au silence.
    bot = httpx.Client(base_url=f"https://api.telegram.org/bot{token}/", timeout=40)
    files = httpx.Client(base_url=f"https://api.telegram.org/file/bot{token}/", timeout=40)
    return Telegram(bot, files, httpx.Client(base_url=s.api_url, timeout=120))


# Point d'entrée du programme (« python -m medimaint.telegram ») : vérifie le jeton puis boucle indéfiniment.
def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    client = get_client()
    # getMe : renvoie l'identité du bot ; sert ici à vérifier que le jeton est valide.
    me = client.call("getMe")
    if not me:
        raise SystemExit("Jeton Telegram refusé : vérifier TELEGRAM_TOKEN.")
    if not allowed_users():
        log.warning("TELEGRAM_USERS est vide : le bot répondra seulement « accès non autorisé ».")
    log.info("Bot @%s prêt. Ctrl+C pour arrêter.", me.get("username"))
    # Boucle infinie : on attend les messages jusqu'à Ctrl+C.
    while True:
        try:
            client.poll_once()
        except httpx.HTTPError as exc:
            # Coupure réseau : on attend un peu puis on reprend, sans perdre les messages (Telegram les garde 24 h).
            log.warning("Telegram injoignable (%s), nouvel essai dans 5 s", type(exc).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
