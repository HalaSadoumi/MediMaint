"""Tests hors ligne : base temporaire, modèle et recherche simulés. Aucun appel réseau."""
# ============================================================================================
# LES TESTS AUTOMATIQUES (pytest) : COMMENT ÇA MARCHE
#   - Lancer tous les tests : « uv run pytest » (ou « .venv\Scripts\python -m pytest -q »).
#   - pytest trouve tout seul les fichiers tests/test_*.py et y exécute chaque fonction test_*.
#   - « assert condition » : si la condition est fausse, le test échoue et pytest affiche pourquoi.
#   - Une FIXTURE (@pytest.fixture) prépare quelque chose dont un test a besoin (une base vide, une API de test,
#     un faux modèle...). Un test la demande simplement en la nommant en paramètre : def test_x(api, model): ...
#   - monkeypatch : outil de pytest qui remplace temporairement une fonction ou une variable d'environnement,
#     et remet tout en place après le test.
# Ce fichier conftest.py est chargé automatiquement par pytest : ses fixtures sont disponibles dans tous les tests.
#
# PRINCIPE : DES TESTS RAPIDES, GRATUITS ET REPRODUCTIBLES
# Aucun appel au vrai modèle (FakeModel), ni à Qdrant (fausse recherche), ni au réseau (faux serveurs Telegram).
# On teste ainsi la LOGIQUE du projet (droits, approbations, vérification des preuves...) en quelques minutes.
# La qualité réelle des réponses, elle, est mesurée à part par evaluation/run_eval.py.
# ============================================================================================
from __future__ import annotations

import json
import os
import secrets

import httpx
import pytest
from cryptography.fernet import Fernet

# Secrets aléatoires propres aux tests, définis AVANT tout import du projet (la configuration les lira).
os.environ.update(JWT_SECRET=secrets.token_hex(32), APPROVAL_SECRET=secrets.token_hex(32),
                  DATA_KEY=Fernet.generate_key().decode(), DEMO_PASSWORD="test-" + secrets.token_hex(4))


# Chaque test s'exécute dans un dossier temporaire avec des secrets de test : aucun accès aux vraies données,
# au vrai modèle ni au réseau.
@pytest.fixture(autouse=True)
# autouse=True : cette fixture s'applique à TOUS les tests sans qu'on ait à la demander.
# tmp_path : dossier temporaire neuf fourni par pytest pour chaque test.
def environment(tmp_path, monkeypatch):
    from medimaint import db, storage
    from medimaint.agent import graph
    from medimaint.config import get_settings
    for name in ("DATABASE_URL", "QDRANT_URL", "MINIO_ENDPOINT"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WARM_UP", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")       # les tests n'envoient jamais de trace
    # Les caches (lru_cache) sont vidés pour que la nouvelle configuration (dossier temporaire) soit prise en compte.
    for cached in (get_settings, db._factory, storage.get_store, graph.get_graph):
        cached.cache_clear()
    from scripts.setup import seed_database
    seed_database()
    # yield : ce qui précède s'exécute avant le test, ce qui suit après (nettoyage : fermeture des connexions).
    yield
    if graph.get_graph.cache_info().currsize:
        graph.get_graph().checkpointer.conn.close()
    db._factory().kw["bind"].dispose()


# Extrait de document fictif renvoyé par la fausse recherche.
DOC = {"uid": "module_oxygen_concentrator@2024-12#section_14_3", "document_id": "module_oxygen_concentrator",
       "version": "2024-12", "page": 14, "element_id": "section_14_3", "kind": "section",
       "title": "TROUBLESHOOTING FAILURES > No flow from oxygen ports", "equipment_type": "oxygen_concentrator",
       "brand": None, "image_key": None, "score": 5.0, "text": "Check: Oxygen outlet port for debris or blockages"}


# Faux modèle : renvoie des réponses préparées selon le prompt, et enregistre chaque appel pour les vérifications.
class FakeModel:
    """Modèle programmable : `replies[prompt]` est une valeur ou une liste consommée dans l'ordre."""

    def __init__(self):
        # calls : noms des prompts appelés ; replies : réponses programmées par le test ; prompts : messages reçus.
        self.calls, self.replies, self.prompts = [], {}, []

    def ask(self, messages, schema, *, vision, timeout):
        from medimaint import llm
        from medimaint.schemas import EvidenceCheck, ModelAnswer, TicketDraft, VisualAnalysis
        # Le schéma demandé indique quel prompt est appelé.
        name = {ModelAnswer: "answer", EvidenceCheck: "check", TicketDraft: "ticket", VisualAnalysis: "visual"}[schema]
        self.calls.append(name)
        self.prompts.append(str(messages))
        reply = self.replies.get(name, DEFAULTS[name])
        # Une liste donne une réponse différente à chaque appel (la dernière est répétée) ; une exception simule une panne.
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, Exception):
            raise reply
        return llm.LLMResult(schema.model_validate(reply), 100, "fake")


# Réponse par défaut du faux modèle, qui cite l'extrait DOC.
ANSWER = {"status": "answered", "answer": "Vérifier que le port de sortie n'est pas obstrué.",
          "citations": [{"document_id": DOC["document_id"], "page": 14, "element_id": "section_14_3"}],
          "visual_observations": [], "hypotheses": [], "uncertainties": [], "clarification_question": None}
DEFAULTS = {"answer": ANSWER,
            "check": {"claims": [{"number": 1, "supported": True}], "contradiction_between_sources": False},
            "ticket": {"title": "Concentrateur : débit nul", "description": "Contrôler le port de sortie."},
            "visual": {"legible": True, "equipment_type": "oxygen_concentrator", "brand_text": None,
                       "displayed_text": None, "indicators": [], "observations": ["appareil gris"],
                       "unreadable_details": []}}


# Remplace l'appel au vrai LLM par le faux modèle.
@pytest.fixture
def model(monkeypatch):
    from medimaint import llm
    fake = FakeModel()
    monkeypatch.setattr(llm, "structured", fake.ask)
    return fake


# Remplace la recherche par une liste d'extraits contrôlée par le test.
@pytest.fixture
def docs(monkeypatch):
    """Recherche simulée ; la liste est modifiable par le test."""
    from langchain_core.documents import Document

    from medimaint.rag import retriever
    found = [dict(DOC)]

    # Renvoie la liste `found` au format LangChain, sans index ni encodeur.
    def search(self, query, *, run_manager=None):
        return [Document(page_content=d["text"], metadata={k: v for k, v in d.items() if k != "text"}) for d in found]

    monkeypatch.setattr(retriever.MultimodalRetriever, "_get_relevant_documents", search)
    return found


# Appelle les fonctions du serveur MCP directement, sans réseau ; les appels sont enregistrés.
@pytest.fixture
def direct_mcp(monkeypatch):
    """Remplace le transport HTTP par un appel direct aux fonctions du serveur, jetons compris."""
    from medimaint import mcp_client, mcp_server
    from medimaint.security import issue_access_token, read_access_token
    functions = {"get_equipment_history": mcp_server.history, "get_open_tickets": mcp_server.open_tickets,
                 "create_ticket": mcp_server.create}
    calls = []

    # Même chemin qu'en réel : jeton émis puis relu, et refus convertis en MCPError.
    def call(tool, arguments, principal, timeout=15):
        calls.append((tool, json.loads(json.dumps(arguments))))
        try:
            return functions[tool](read_access_token(issue_access_token(principal, 2)), **arguments)
        except (PermissionError, ValueError) as exc:
            raise mcp_client.MCPError(str(exc)) from exc

    monkeypatch.setattr(mcp_client, "call_tool", call)
    return calls


# TestClient : appelle l'API FastAPI directement en mémoire, comme un navigateur le ferait, sans démarrer de serveur.
# Client de test de l'API, avec faux modèle, fausse recherche et MCP direct.
@pytest.fixture
def api(model, docs, direct_mcp):
    from fastapi.testclient import TestClient

    from medimaint.api import _failures, app
    # Réinitialise le compteur d'échecs de connexion entre deux tests.
    _failures.clear()
    with TestClient(app) as client:
        client.headers.clear()

        # Connexion d'un compte de démonstration ; renvoie l'en-tête Authorization à joindre aux requêtes.
        def login(username):
            token = client.post("/auth/login", json={"username": username, "password": os.environ["DEMO_PASSWORD"]})
            return {"Authorization": "Bearer " + token.json()["access_token"]}

        client.login = login
        yield client


# Compte Telegram autorisé (relié à amina) et conversation utilisés par les tests Telegram et vocaux.
USER_ID, CHAT_ID = 111222333, 444555666


# Client Telegram branché sur l'API de test ; les appels à Telegram sont interceptés par un faux transport.
# httpx.MockTransport : intercepte les requêtes HTTP et y répond avec la fonction fournie (faux serveur).
@pytest.fixture
def telegram(api, monkeypatch):
    from corpus.download import PHOTO_DIR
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
