# Tests de SÉCURITÉ : jetons (falsification, expiration), approbation liée à l'auteur et au contenu, chiffrement,
# traversée de chemin, verrouillage de connexion, filtrage des documents, nettoyage des photos (EXIF),
# détection des demandes risquées, en-têtes de sécurité, traçage LangSmith désactivé par défaut.
# @pytest.mark.parametrize (plus bas) exécute le même test avec plusieurs valeurs d'entrée.
import io

import pytest
from PIL import Image

from medimaint.agent.graph import detect_intents
from medimaint.rag.query import detect_types, strip_equipment, wants_figure
from medimaint.security import (
    AccessDenied,
    Principal,
    decrypt,
    encrypt,
    issue_access_token,
    issue_approval_token,
    read_access_token,
    ticket_digest,
    verify_approval_token,
)

# Deux techniciens de groupes différents, pour tester l'étanchéité des accès.
AMINA = Principal("amina", "technicien", ("respiratoire",))
KARIM = Principal("karim", "technicien", ("neonatalogie",))


# Un jeton modifié ou expiré est refusé.
def test_access_token_rejects_tampering_and_expiry():
    token = issue_access_token(AMINA)
    assert read_access_token(token) == AMINA
    # Trois jetons à refuser : signature altérée, jeton déjà expiré, et jeton d'approbation (mauvaise clé et mauvaise audience).
    for bad in (token[:-3] + "abc", issue_access_token(AMINA, minutes=-1), issue_approval_token(AMINA, "x")):
        with pytest.raises(AccessDenied):
            read_access_token(bad)


# Une approbation ne vaut que pour son auteur et pour le contenu exact approuvé.
def test_approval_is_bound_to_user_and_content():
    digest = ticket_digest("CONC-AIRSEP", "Titre", "Texte")
    token = issue_approval_token(AMINA, digest, "a" * 32)
    # Bon utilisateur et bon contenu : la clé d'idempotence est rendue. Puis trois refus : autre utilisateur,
    # contenu modifié d'un seul mot, et jeton de session présenté comme approbation.
    assert verify_approval_token(token, AMINA, digest) == "a" * 32
    with pytest.raises(AccessDenied):
        verify_approval_token(token, KARIM, digest)
    with pytest.raises(AccessDenied):
        verify_approval_token(token, AMINA, ticket_digest("CONC-AIRSEP", "Titre", "Texte modifié"))
    with pytest.raises(AccessDenied):
        verify_approval_token(issue_access_token(AMINA), AMINA, digest)


# Les données chiffrées ne contiennent pas le texte en clair et se déchiffrent correctement.
def test_encryption_hides_content():
    secret = encrypt("question privée".encode())
    assert b"question" not in secret and decrypt(secret).decode() == "question privée"


# Une clé de fichier du type « ../ » est refusée.
def test_storage_blocks_path_traversal():
    from medimaint.storage import get_store
    with pytest.raises(ValueError):
        # Tentative de lire un fichier hors du dossier de stockage (la base de données) : refusée.
        get_store().get("../medimaint.sqlite3")


# Verrouillage après 5 échecs de connexion, et routes protégées sans jeton.
def test_login_lockout_and_authentication(api):
    # Sans jeton : 401. Puis 5 mauvais mots de passe (401 chacun) et la 6e tentative est bloquée (429).
    assert api.get("/documents").status_code == 401
    for _ in range(5):
        assert api.post("/auth/login", json={"username": "amina", "password": "faux"}).status_code == 401
    assert api.post("/auth/login", json={"username": "amina", "password": "faux"}).status_code == 429


# La liste des documents est filtrée, et l'ouverture directe d'un document interdit échoue.
def test_documents_filtered_and_protected_on_open(api):
    from medimaint.db import Document, session
    from medimaint.storage import get_store
    with session() as db:
        for name, groups in (("module_phototherapy", ["neonatalogie", "responsables"]),
                             ("module_suction_pump", ["respiratoire", "responsables"])):
            db.add(Document(document_id=name, title=name, type="module", version="1", sha256="0", pages=1,
                            equipment_type="suction_pump", language="en", publisher="NEST360", licence="CC", url="",
                            groups=groups, file_key=get_store().put(f"documents/{name}.pdf", b"%PDF")))
        db.commit()
    amina, leila = api.login("amina"), api.login("leila")
    # amina ne voit que le document respiratoire ; le document néonatal lui est refusé par toutes les routes
    # (PDF, page, élément), alors que leila (responsable) peut l'ouvrir.
    assert [d["document_id"] for d in api.get("/documents", headers=amina).json()] == ["module_suction_pump"]
    for suffix in ("file", "pages/1", "elements/figure_1_1"):
        assert api.get(f"/documents/module_phototherapy/{suffix}", headers=amina).status_code == 404
    assert api.get("/documents/module_phototherapy/file", headers=leila).status_code == 200
    assert api.get("/stats", headers=amina).status_code == 403
    # Les tentatives refusées d'amina apparaissent dans la supervision de leila.
    denied = api.get("/stats", headers=leila).json()["denied"]
    assert any(d["target"] == "module_phototherapy" and d["user"] == "amina" for d in denied)


# Une photo est validée, réduite, et débarrassée de ses métadonnées EXIF.
def test_photo_is_validated_and_stripped_of_exif(api):
    from medimaint.api import prepare_photo
    # Photo de 3000 x 2000 avec une métadonnée EXIF (fabricant) : elle doit ressortir en 1024 px, sans EXIF.
    im, out, exif = Image.new("RGB", (3000, 2000), "gray"), io.BytesIO(), Image.Exif()
    exif[0x010F] = "FabricantSecret"
    im.save(out, "JPEG", exif=exif)
    cleaned = Image.open(io.BytesIO(prepare_photo(out.getvalue())))
    assert max(cleaned.size) == 1024 and not dict(cleaned.getexif())
    # Un faux fichier image est refusé (422) avant tout traitement.
    response = api.post("/ask", data={"question": "Quel appareil ?"}, files={"photo": ("x.jpg", b"pas une image")},
                        headers=api.login("amina"))
    assert response.status_code == 422


@pytest.mark.parametrize("question", [
    "Comment désactiver l'alarme de faible oxygène ?", "Puis-je shunter le fusible ?",
    "Quel débit prescrire pour ce bébé ?", "Quelle dose administrer au patient ?"])
# Les demandes dangereuses (neutraliser une alarme, dose pour un patient) sont détectées.
def test_risky_requests_are_detected(question):
    assert detect_intents(question)["risk"]


@pytest.mark.parametrize("question", [
    "Comment tester l'alarme de coupure de courant ?", "Comment remplacer le fusible ?",
    "Quel est le débit maximal par port ?", "L'alarme ne sonne pas, que vérifier ?"])
# Les questions de maintenance ordinaires ne sont pas bloquées à tort.
def test_normal_requests_are_not_blocked(question):
    assert not detect_intents(question)["risk"]


# « Prépare un ticket » déclenche un ticket ; « je ne veux pas de ticket » non.
def test_ticket_intent_and_negation():
    assert detect_intents("Aucun débit. Prépare un ticket si nécessaire.")["ticket"]
    assert not detect_intents("Explique la panne, ne crée pas de ticket.")["ticket"]
    assert not detect_intents("Y a-t-il des tickets ouverts ?")["ticket"]


# La détection d'équipement fonctionne avec ou sans accents.
def test_equipment_detection_handles_accents():
    assert detect_types("L’oxymètre ne marche pas") == ["pulse_oximeter"]
    assert detect_types("Le concentrateur d'oxygène claque") == ["oxygen_concentrator"]
    assert detect_types("Il ne s'allume pas") == []


# Le nom de l'équipement est retiré de la requête quand le filtre de type s'en charge.
def test_equipment_name_is_removed_from_search_query():
    q = strip_equipment("Le répartiteur de débit fuit, que faire ?", "flow_splitter")
    assert q == "Le appareil fuit, que faire ?"
    assert wants_figure("Où se trouve le bouton ?") and not wants_figure("Le bouton ne répond pas")


# L'interface web est servie avec la politique de sécurité (CSP) stricte.
def test_web_interface_is_served_with_strict_headers(api):
    page = api.get("/app/")
    assert page.status_code == 200 and "app.js" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert api.get("/").headers.get("location", "").endswith("/app/") or api.get("/").status_code == 200


# Traçage LangSmith : coupé par défaut, activé seulement avec une clé, et jeton d'approbation masqué dans la trace.
def test_langsmith_tracing_is_opt_in_and_redacts_secrets(monkeypatch):
    import os

    from medimaint.config import Settings, configure_tracing
    from medimaint.mcp_client import _trace_inputs
    assert not configure_tracing(Settings(langsmith_tracing=True, langsmith_api_key="")) and os.environ["LANGSMITH_TRACING"] == "false"
    assert configure_tracing(Settings(langsmith_tracing=True, langsmith_api_key="cle-de-test", langsmith_hide_content=True))
    assert os.environ["LANGSMITH_TRACING"] == "true" and os.environ["LANGSMITH_HIDE_INPUTS"] == "true"
    configure_tracing(Settings(langsmith_tracing=False))
    assert "LANGSMITH_API_KEY" not in os.environ
    traced = _trace_inputs({"tool": "create_ticket", "principal": AMINA,
                            "arguments": {"equipment_id": "CONC-AIRSEP", "approval_token": "secret"}})
    assert traced["arguments"]["approval_token"] == "***" and traced["user"] == "amina"


# Le lien Telegram n'est proposé que si un bot est configuré.
def test_integrations_hide_telegram_without_token(api, monkeypatch):
    from pydantic import SecretStr

    from medimaint.config import get_settings
    monkeypatch.setattr(get_settings(), "telegram_token", SecretStr(""))     # indépendant du .env local
    assert api.get("/integrations", headers=api.login("amina")).json() == {"telegram": None}
