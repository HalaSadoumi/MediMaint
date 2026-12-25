"""Télécharge le corpus RÉEL : documents, photos libres et rapports d'incident FDA.

Usage : uv run python -m corpus.download
Les PDF ne sont pas versionnés dans Git : ils sont récupérés chez leur éditeur puis
comparés à l'empreinte SHA-256 enregistrée dans sources.json.
"""
# ============================================================================================
# RÔLE DU FICHIER
# Récupère toutes les données RÉELLES du projet (exigence : aucune donnée inventée) :
#   - 46 PDF de maintenance (modules NEST360, aide-mémoire, corrigés, spécification de l'OMS) ;
#   - des photos libres de droits d'équipements (Wikimedia Commons), pour les tests avec image ;
#   - des rapports d'incidents publics de la FDA (base MAUDE), qui jouent le rôle d'« historique ».
# POURQUOI NE PAS METTRE LES PDF DANS GIT ?
# Ils appartiennent à leurs éditeurs : on ne les redistribue pas. Chacun les télécharge à la source.
# L'empreinte SHA-256 notée dans sources.json garantit que tout le monde indexe exactement le même fichier.
# ============================================================================================
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

import httpx

from corpus.equipment import TYPES

# ROOT = dossier corpus/ ; les PDF vont dans corpus/pdf et les photos dans corpus/photos (ignorés par Git).
ROOT = Path(__file__).resolve().parent
PDF_DIR, PHOTO_DIR = ROOT / "pdf", ROOT / "photos"
SOURCES, FDA_FILE = ROOT / "sources.json", ROOT / "fda_events.json"
# API publique openFDA : rapports d'incidents sur les dispositifs médicaux (base MAUDE).
FDA_URL = "https://api.fda.gov/device/event.json"


# Catalogue des sources (documents, photos) : URL, empreinte, licence et groupes d'accès.
def load_sources() -> dict:
    return json.loads(SOURCES.read_text(encoding="utf-8"))


# Télécharge chaque PDF chez son éditeur et vérifie son empreinte : un fichier modifié est refusé.
def fetch_documents(client: httpx.Client) -> None:
    PDF_DIR.mkdir(exist_ok=True)
    # Chaque entrée de sources.json décrit un document : identifiant, titre, URL, empreinte, licence, groupes...
    for doc in load_sources()["documents"]:
        path = PDF_DIR / f"{doc['document_id']}.pdf"
        # Déjà présent et identique : rien à faire.
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == doc["sha256"]:
            continue
        # Téléchargement chez l'éditeur (NEST360, OMS...) ; raise_for_status arrête tout en cas d'erreur HTTP.
        data = client.get(doc["url"]).raise_for_status().content
        # L'empreinte SHA-256 garantit qu'on indexe exactement le document qui a été relu et annoté.
        digest = hashlib.sha256(data).hexdigest()
        if digest != doc["sha256"]:
            raise SystemExit(f"{doc['document_id']} : le fichier publié a changé (empreinte {digest}). "
                             "Relire le document avant de mettre à jour sources.json.")
        path.write_bytes(data)
        print("document", path.name)


# Photos libres de droits (Wikimedia Commons), utilisées pour les scénarios avec image.
def fetch_photos(client: httpx.Client) -> None:
    PHOTO_DIR.mkdir(exist_ok=True)
    for photo in load_sources()["photos"]:
        path = PHOTO_DIR / photo["file"]
        if path.exists():
            continue
        # Wikimedia limite le débit (HTTP 429) : jusqu'à 4 tentatives, avec une attente croissante.
        # Stratégie de « nouvelles tentatives avec attente croissante » : 10 s, 20 s, 30 s...
        for attempt in range(4):
            response = client.get(photo["url"])
            if response.status_code != 429:
                break
            time.sleep(10 * (attempt + 1))
        path.write_bytes(response.raise_for_status().content)
        print("photo", path.name)
        time.sleep(2)


# per_type : nombre maximal de rapports conservés par type d'équipement.
def fetch_fda(client: httpx.Client, per_type: int = 12) -> None:
    """Rapports publics MAUDE (domaine public) ; le texte brut est conservé, non réécrit."""
    # Déjà téléchargé : on ne refait pas les requêtes (le fichier fda_events.json sert de cache).
    if FDA_FILE.exists():
        return
    events: list[dict] = []
    for t in TYPES.values():
        # Codes produit FDA de la classe d'appareil, ex. CAW pour les concentrateurs d'oxygène.
        codes = " ".join(f'"{c}"' for c in t.fda_codes)
        # Rapports limités aux codes produit FDA du type d'appareil : une recherche par marque seule ramènerait
        # des appareils sans rapport portant le même nom.
        same_class = f"device.device_report_product_code:({codes})"
        # Une requête par marque documentée, puis une requête générale sur toute la classe d'appareil.
        queries = [(b, f'(device.brand_name:"{b}" device.manufacturer_d_name:"{b}") AND {same_class}')
                   for b in t.brands]
        queries.append((None, same_class))
        # Rapports retenus pour ce type, indexés par numéro (évite les doublons entre requêtes).
        found: dict[str, dict] = {}
        for brand, query in queries:
            # params : paramètres de la requête, ajoutés à l'URL (?search=...&sort=...&limit=40).
            response = client.get(FDA_URL, params={
                # Seulement les dysfonctionnements (pas les accidents cliniques), depuis 2012, du plus récent au plus ancien.
                "search": f'{query} AND event_type:"Malfunction" AND date_of_event:[2012-01-01 TO 2026-12-31]',
                "sort": "date_of_event:desc", "limit": 40})
            # Pause entre deux requêtes : respecte la limite de débit de l'API sans clé.
            time.sleep(0.4)
            # openFDA répond 404 quand aucun rapport ne correspond : ce n'est pas une erreur.
            if response.status_code == 404:
                continue
            kept = 0
            for r in response.raise_for_status().json()["results"]:
                # Récit de l'incident (section « Description ») et problèmes signalés, hors événements cliniques.
                text = next((m["text"] for m in r.get("mdr_text", [])
                             if m["text_type_code"].startswith("Description")), "")
                problems = [p for p in r.get("product_problems") or [] if p and "Adverse Event" not in p]
                # « or [{}] » : si la liste des appareils est absente ou vide, on prend un dictionnaire vide pour éviter une erreur.
                device = (r.get("device") or [{}])[0]
                # On ignore les récits trop courts ou trop longs, les rapports sans problème et les doublons.
                if not 60 <= len(text) <= 1200 or not problems or r["report_number"] in found:
                    continue
                # Date au format AAAAMMJJ convertie en AAAA-MM-JJ.
                d = r["date_of_event"]
                found[r["report_number"]] = {
                    "report_number": r["report_number"], "date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                    "equipment_type": t.id, "brand_query": brand, "device_brand": device.get("brand_name"),
                    "manufacturer": device.get("manufacturer_d_name"), "problems": problems,
                    "narrative": re.sub(r"\s+", " ", text).strip()}
                kept += 1
                # Pour un type avec marques : moitié des rapports par marque ; sinon, tous sur la classe.
                if kept >= per_type // (2 if t.brands else 1):
                    break
        events += found.values()
        print("FDA", t.id, len(found))
    FDA_FILE.write_text(json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")


# Télécharge tout ce qui manque : documents, photos, puis rapports FDA.
def main() -> None:
    # User-Agent générique, sans donnée personnelle.
    headers = {"User-Agent": "medimaint-demo/1.0 (projet pedagogique; python-httpx)"}
    # follow_redirects=True : suit les redirections HTTP (fréquentes sur les sites des éditeurs).
    with httpx.Client(timeout=120, follow_redirects=True, headers=headers) as client:
        fetch_documents(client)
        fetch_photos(client)
        fetch_fda(client)
    print("Corpus prêt :", len(list(PDF_DIR.glob("*.pdf"))), "documents,", len(list(PHOTO_DIR.glob("*.jpg"))), "photos")


if __name__ == "__main__":
    main()
