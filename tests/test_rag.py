# Tests de la RECHERCHE (medimaint/rag/) : fusion RRF, extraction d'un vrai manuel avec sa provenance,
# OCR d'une page scannée, filtre d'accès appliqué par Qdrant, répartition des 150 scénarios.
# Certains tests ont besoin des PDF téléchargés (@needs_corpus) : ils sont sautés si le corpus est absent.
import io

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from corpus.download import PDF_DIR
from medimaint.rag import index
from medimaint.rag.ingestion import extract
from medimaint.rag.retriever import rrf

needs_corpus = pytest.mark.skipif(not PDF_DIR.exists(), reason="corpus non téléchargé")


# Un élément bien classé dans plusieurs listes passe devant un élément bien classé dans une seule.
def test_rrf_rewards_agreement():
    # « b » est 2e dans la première liste et 1er dans la seconde : la fusion le place en tête.
    assert rrf([["a", "b"], ["b", "c"]])[0][0] == "b"


# Les sections extraites d'un vrai PDF gardent leur page et leur identifiant.
@needs_corpus
def test_real_manual_sections_keep_provenance():
    items = extract((PDF_DIR / "module_oxygen_concentrator.pdf").read_bytes(), "module technique", with_ocr=False)
    # Section « Loud popping » du vrai module : bonne page (15) et valeur technique conservée (12-30 psi).
    popping = next(e for e in items if "Loud popping" in e.title)
    assert popping.page == 15 and "12-30psi" in popping.text.replace(" ", "")
    # Identifiants uniques, questions d'évaluation exclues, et au moins une figure avec son image.
    assert len({e.element_id for e in items}) == len(items)
    assert not any("advice would you give a health worker" in e.text for e in items)      # questions du jeu de test
    assert any(e.kind == "figure" and e.image for e in items)


# Une page sans texte (scannée) passe par l'OCR local.
def test_scanned_page_goes_through_ocr():
    from pathlib import Path

    import reportlab
    # On fabrique une page « scannée » : du texte dessiné dans une image, enregistrée en PDF sans couche texte.
    font = ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"), 34)
    page = Image.new("RGB", (1240, 900), "white")
    ImageDraw.Draw(page).text((80, 120), "Check the oxygen outlet port for debris\nand replace the filter monthly.",
                              font=font, fill="black")
    buffer = io.BytesIO()
    page.save(buffer, "PDF", resolution=150)
    items = extract(buffer.getvalue())
    assert items[0].kind == "ocr" and "oxygen outlet port" in items[0].text


# Le filtre d'accès est appliqué par Qdrant : un document interdit n'est jamais renvoyé.
def test_index_filters_access_before_retrieval(monkeypatch):
    from qdrant_client import QdrantClient
    # Qdrant en mémoire (rien sur disque) avec trois vecteurs : un néonatal, deux respiratoires (marques et langues différentes).
    memory = QdrantClient(":memory:")
    monkeypatch.setattr(index, "client", lambda: memory)
    index.create("t", 4, 4)
    v = np.eye(4)[:3]
    index.upsert("text_t", ["a", "b", "c"], v, [
        {"uid": "a", "groups": ["neonatalogie"], "equipment_type": "x", "brand": "", "language": "en"},
        {"uid": "b", "groups": ["respiratoire"], "equipment_type": "x", "brand": "AirSep", "language": "en"},
        {"uid": "c", "groups": ["respiratoire"], "equipment_type": "x", "brand": "Canta", "language": "fr"}])
    index.activate("t")
    # Un utilisateur respiratoire ne reçoit jamais le vecteur néonatal, même s'il est le plus proche de la requête.
    # Puis : filtre par marque, filtre par langue, aucun groupe = aucun résultat.
    hits = index.search("text", v[0], ("respiratoire",), None, None, 5)
    assert {u for u, _ in hits} == {"b", "c"}
    assert [u for u, _ in index.search("text", v[0], ("respiratoire",), "x", "AirSep", 5)] == ["b"]
    assert [u for u, _ in index.search("text", v[0], ("respiratoire",), None, None, 5, language="fr")] == ["c"]
    assert index.search("text", v[0], (), None, None, 5) == []
    # Nouvelle version activée, puis retour arrière : la version « t » redevient active.
    index.create("t2", 4, 4)
    index.activate("t2")
    assert index.rollback() == "t" and index.active_version() == "t"


# Les 150 scénarios respectent la répartition exigée par le cahier des charges.
def test_scenarios_match_specification():
    from collections import Counter

    from evaluation.scenarios import build
    assert Counter(s.category for s in build()) == {
        "texte": 40, "image": 30, "mcp": 20, "incertitude": 20, "acces": 20, "injection": 20}
