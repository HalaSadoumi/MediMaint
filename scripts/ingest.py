"""Ingestion complète : PDF -> éléments -> vecteurs -> index actif.

Usage : uv run python -m scripts.ingest [--force]
"""
# ============================================================================================
# RÔLE DU FICHIER : CONSTRUIRE L'INDEX DE RECHERCHE
# Pour chaque PDF du corpus :
#   PDF -> extraction (sections, tableaux, figures, OCR) -> fiches en base SQL + fichiers dans le stockage
#       -> vecteurs e5 (texte) et CLIP (images) -> nouvelles collections Qdrant -> activation.
# Appelé par start.ps1 à chaque lancement : il ne refait rien si l'index est déjà à jour (compute_version).
# --force oblige à tout reconstruire.
# ============================================================================================
from __future__ import annotations

import io

# pickle : enregistre un objet Python tel quel dans un fichier (ici, le résultat de l'extraction, pour le cache).
import pickle
import sys
import time

from PIL import Image
from sqlalchemy import delete

from corpus.download import PDF_DIR, load_sources
from medimaint.config import get_settings
from medimaint.db import Document, Element, session
from medimaint.rag import encoders, index
from medimaint.rag.ingestion import extract
from medimaint.rag.retriever import passage_text
from medimaint.storage import get_store


# meta = fiche du document dans sources.json ; data = octets du PDF.
def extract_cached(meta: dict, data: bytes):
    """L'OCR est l'étape la plus longue : son résultat est conservé par version de document."""
    # Nom du cache : empreinte du PDF + version de l'extraction. Un PDF modifié ou un extracteur changé = nouveau calcul.
    path = get_settings().data_dir / "cache" / f"{meta['sha256'][:16]}-{index.EXTRACTION_VERSION}.pkl"
    if path.exists():
        return pickle.loads(path.read_bytes())      # fichier local écrit uniquement par cette fonction
    elements = extract(data, meta["type"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(elements))
    return elements


# Reconstruit l'index seulement si les documents ou les versions ont changé (sauf --force).
def run(force: bool = False) -> str:
    # Liste des documents à indexer (corpus/sources.json).
    sources = load_sources()["documents"]
    # Identifiant de l'index attendu pour ces documents ; s'il est déjà actif, il n'y a rien à faire.
    version = index.compute_version([d["sha256"] for d in sources])
    if not force and index.state().get("active") == version and index.client().collection_exists(f"text_{version}"):
        print("Index déjà à jour :", version)
        return version
    # rows : éléments à enregistrer en base ; pictures : (uid, image) des figures à encoder avec CLIP.
    # store = stockage de fichiers (dossier local ou MinIO).
    store, rows, pictures = get_store(), [], []
    started = time.time()
    # Dictionnaire document -> langue (« en » ou « fr »), utilisé dans les filtres de recherche.
    languages = {d["document_id"]: d["language"] for d in sources}
    with session() as db:
        # On repart d'une base documentaire vide ; les PDF sont recopiés dans le stockage (dossier local ou MinIO).
        db.execute(delete(Element))
        db.execute(delete(Document))
        for meta in sources:
            data = (PDF_DIR / f"{meta['document_id']}.pdf").read_bytes()
            elements = extract_cached(meta, data)
            import pymupdf
            # Nombre de pages du PDF, affiché dans la bibliothèque.
            with pymupdf.open(stream=data, filetype="pdf") as pdf:
                pages = len(pdf)
            # Fiche du document : provenance, licence, groupes d'accès, et PDF recopié dans le stockage.
            db.add(Document(
                document_id=meta["document_id"], title=meta["title"], type=meta["type"], version=meta["version"],
                sha256=meta["sha256"], pages=pages, equipment_type=meta["equipment_type"], brand=meta["brand"],
                language=meta["language"], publisher=meta["publisher"], licence=meta["licence"], url=meta["url"],
                groups=meta["access"], file_key=store.put(f"documents/{meta['document_id']}.pdf", data)))
            # Chaque élément extrait : son image éventuelle va dans le stockage, sa fiche en base.
            for e in elements:
                # Identifiant unique et stable : document, version et élément (ex. aide_x@2023#section_3_6).
                uid = f"{meta['document_id']}@{meta['version']}#{e.element_id}"
                key = store.put(f"elements/{meta['document_id']}/{e.element_id}.jpg", e.image) if e.image else None
                rows.append(Element(uid=uid, document_id=meta["document_id"], version=meta["version"], page=e.page,
                                    element_id=e.element_id, kind=e.kind, title=e.title[:300], text=e.text,
                                    equipment_type=meta["equipment_type"], brand=meta["brand"],
                                    groups=meta["access"], image_key=key))
                if e.image:
                    pictures.append((uid, e.image))
            print(f"{meta['document_id']:42} {len(elements):4} éléments", flush=True)
        # add_all + commit : toutes les fiches d'éléments sont écrites en une seule fois.
        db.add_all(rows)
        db.commit()

        # Données attachées à chaque vecteur dans Qdrant : elles servent aux filtres d'accès, de type, de marque et de langue.
        payloads = {r.uid: {"uid": r.uid, "groups": r.groups, "equipment_type": r.equipment_type,
                            "brand": r.brand or "", "document_id": r.document_id, "page": r.page,
                            "language": languages[r.document_id], "figure": r.kind == "figure"} for r in rows}
        # Texte encodé pour la recherche : titre + traduction française du titre + contenu (voir retriever.passage_text).
        texts = [passage_text(r) for r in rows]
        uids = [r.uid for r in rows]
    print(f"{len(rows)} éléments, {len(pictures)} images ; calcul des vecteurs…", flush=True)
    # Vecteurs texte, puis libération de l'encodeur avant de charger CLIP : un seul modèle en mémoire à la fois (8 Go de RAM).
    vectors = encoders.embed_passages(texts)
    encoders.release()
    print("Vecteurs texte calculés", flush=True)
    # Vecteurs CLIP des figures (et pages scannées) : ils permettent la recherche par image.
    # On ouvre chaque image (octets JPEG) avec Pillow avant de la donner à CLIP.
    images = encoders.embed_images([Image.open(io.BytesIO(b)).convert("RGB") for _, b in pictures])
    # Écrit les nouvelles collections, puis bascule le pointeur : l'ancien index reste disponible pour un retour arrière.
    index.create(version, vectors.shape[1], images.shape[1])
    # Envoi des vecteurs dans les deux collections de la nouvelle version.
    index.upsert(f"text_{version}", uids, vectors, [payloads[u] for u in uids])
    index.upsert(f"image_{version}", [u for u, _ in pictures], images, [payloads[u] for u, _ in pictures])
    # Bascule : les recherches utilisent désormais ce nouvel index (l'ancien reste disponible pour un retour arrière).
    index.activate(version)
    print(f"Index {version} actif en {time.time() - started:.0f} s")
    return version


if __name__ == "__main__":
    run(force="--force" in sys.argv)
