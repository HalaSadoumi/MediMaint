"""Extraction PyMuPDF + OCR : sections, tableaux, figures et pages, avec provenance."""
# ============================================================================================
# RÔLE DU FICHIER : PREMIÈRE ÉTAPE DU RAG, L'« INGESTION »
# RAG = « Retrieval-Augmented Generation » (génération augmentée par la recherche) :
# au lieu de laisser le modèle répondre de mémoire (au risque d'inventer), on cherche d'abord les passages
# pertinents dans NOS documents, puis on demande au modèle de répondre EN S'APPUYANT sur ces passages et
# en les citant. Pour pouvoir chercher, il faut d'abord découper les PDF en morceaux : c'est ce fichier.
#
# CE QUE PRODUIT extract(pdf)
# Une liste d'« éléments » (classe Extracted), chacun avec sa provenance (page, identifiant) :
#   - section : un morceau de texte sous un titre (au plus MAX_CHARS caractères) ;
#   - table   : un tableau, converti en lignes « cellule | cellule » ;
#   - figure  : un schéma ou une photo du manuel (image JPEG + légende + étiquettes lisibles) ;
#   - ocr     : une page scannée (sans texte numérique), lue par reconnaissance optique de caractères.
# Ces éléments sont ensuite transformés en vecteurs et rangés dans Qdrant par scripts/ingest.py.
#
# OUTILS
#   - PyMuPDF (« pymupdf ») : lit le PDF : texte avec police, taille, couleur et position ; images ; tableaux.
#   - RapidOCR : OCR (« Optical Character Recognition ») local, pour le texte contenu dans des images.
#   - Pillow (PIL) : manipulation d'images (redimensionnement, conversion JPEG).
#
# POURQUOI TANT DE RÈGLES ?
# Un PDF ne contient pas de « paragraphes » : seulement des bouts de texte positionnés sur la page.
# Il faut reconstituer l'ordre de lecture (colonnes), reconnaître les titres (par leur style), recoller
# les puces et les titres sur deux lignes, et ignorer les en-têtes/pieds de page répétés.
# Un bon découpage améliore directement la qualité de la recherche et la précision des citations.
# ============================================================================================
from __future__ import annotations

import io
import re

# unicodedata : normalisation des caractères Unicode (ex. ligature « ﬁ » -> « fi »).
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

import pymupdf
from PIL import Image

# Les nombres 0x004167... sont des couleurs écrites en hexadécimal (0xRRGGBB), comme en CSS (#004167).
# Couleurs (RGB hexadécimal) des titres dans les PDF NEST360 et OMS : un titre se reconnaît à sa couleur et sa graisse.
HEADING_COLORS = {0x004167, 0x0A4067, 0x004166, 0x009290}
# Taille des extraits : assez longs pour garder le contexte, assez courts pour une citation précise.
# MIN_CHARS : un morceau de moins de 40 caractères est trop court pour être utile ; il est ignoré.
MAX_CHARS, MIN_CHARS = 1100, 40
# Pages sans valeur documentaire, ou réservées au jeu de test (questions d'évaluation).
# re.compile(...) : prépare une « expression régulière » (motif de recherche dans du texte).
# Ici : un titre qui commence par l'un de ces mots fait ignorer toute la rubrique.
SKIP_HEADINGS = re.compile(
    r"^(table of contents|abbreviations|nomenclature|introduction|references?( & alerts)?|disclaimer|acknowledg?ments|"
    r"materials summary|\d+ assessment questions|table des mati[eè]res|sommaire|remerciements|bibliographie|"
    r"r[eé]f[eé]rences)\b", re.IGNORECASE)
# Lignes parasites répétées sur chaque page : en-têtes, pieds de page, numéros, dates d'édition.
NOISE = re.compile(r"^(page \d+|nest360|bme/t job aid.*|biomedical engineer/technician education module.*|"
                   r"(january|february|april|august|june|december) 20\d\d|how it works|maintenance & repair|"
                   r"technical scenario .*\(\d of \d\)|comments:|#|\d{1,3})$", re.IGNORECASE)
# Puces de toutes sortes (y compris les caractères privés des polices Wingdings), remplacées par « - ».
BULLET = re.compile(r"^([\uf000-\uf0ff\u2022\u25cf\u2713\u25aa\u00b7]\s*|\u00fc\s+)")


@dataclass
# @dataclass : classe de données simple ; le constructeur Extracted(page, element_id, ...) est généré automatiquement.
class Extracted:
    # Un élément extrait, avec sa provenance exacte (page et identifiant) pour pouvoir le citer.
    page: int
    # ex. « section_12_2 » = 2e section qui commence page 12 ; c'est cet identifiant que le modèle cite.
    element_id: str
    kind: str            # section | table | figure | ocr
    title: str
    text: str
    # octets JPEG de l'image (seulement pour les figures et les pages scannées)
    image: bytes | None = None


@dataclass
class _Line:
    # Une ligne de texte avec sa position sur la page, utilisée pour reconstituer l'ordre de lecture.
    page: int
    # x, y : position de la ligne sur la page (en points ; y grandit vers le bas)
    x: float
    y: float
    text: str
    heading: int         # 0 = corps ; 1 = chapitre ; 2 = sous-titre


def clean(text: str) -> str:
    # Normalise les caractères (ligatures, espaces insécables), retire les traits d'union conditionnels
    # et réduit les espaces multiples.
    # NFKC : forme de normalisation Unicode qui remplace les variantes typographiques par le caractère standard.
    # « \u00ad » est le trait d'union conditionnel (invisible), qui couperait des mots en deux.
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return re.sub(r"[ \t\u200b]+", " ", text).strip()


@lru_cache
def _ocr_engine():
    # RapidOCR : OCR local (modèles ONNX), sans service externe. Chargé une seule fois.
    import logging

    from rapidocr import RapidOCR
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return RapidOCR()


# Lit le texte contenu dans une image et renvoie les lignes reconnues avec assez de confiance.
def ocr(image: Image.Image) -> str:
    import numpy as np
    # RapidOCR attend une image BGR (convention OpenCV) : on inverse l'ordre des canaux RGB.
    result = _ocr_engine()(np.asarray(image.convert("RGB"))[:, :, ::-1].copy())
    # zip associe chaque texte reconnu à son score de confiance (entre 0 et 1).
    pairs = zip(result.txts or (), result.scores or (), strict=False)
    # On ne garde que les lectures dont la confiance dépasse 60 %.
    return "\n".join(t for t, s in pairs if s > 0.6)


def _line_heading(spans: list[dict], text: str, aid: bool) -> int:
    # Décide si une ligne est un titre de chapitre (1), un sous-titre (2) ou du corps de texte (0),
    # d'après la police, la taille et la couleur de son premier fragment.
    # spans = fragments de la ligne ayant chacun leur style (police, taille, couleur).
    first = next((s for s in spans if s["text"].strip()), spans[0])
    bold = any(k in first["font"] for k in ("Bold", "Black"))
    if re.match(r"^Annexe \d|^\d\. [A-ZÉ]", text) and first["size"] >= 15:   # titres de l'OMS, non gras
        return 1
    if not bold or first["color"] not in HEADING_COLORS or len(text) < 3:
        return 0
    if first["color"] == 0x004166:                      # actions en gras des corrigés
        return 0
    if aid:
        # Aide-mémoire : les rubriques de maintenance préventive/corrective sont des chapitres.
        return 1 if re.match(r"(PREVENTIVE|CORRECTIVE) MAINT", text) or first["size"] >= 13 else 2
    return 1 if "Black" in first["font"] or first["size"] >= 13 or re.match(r"^\d+(\.\d+)? \D", text) else 2


# Lit toutes les lignes de texte d'une page, avec leur position et leur niveau de titre.
# two_columns=True pour les aide-mémoire, mis en page sur deux colonnes.
def _page_lines(page: pymupdf.Page, number: int, two_columns: bool) -> list[_Line]:
    lines, height, middle = [], page.rect.height, page.rect.width / 2
    # get_text("dict") : structure détaillée de la page -> blocs -> lignes -> fragments (spans).
    for block in page.get_text("dict")["blocks"]:
        rows = block.get("lines", ())
        # Un paragraphe d'introduction en couleur n'est pas un titre.
        prose = any(len("".join(s["text"] for s in ln["spans"])) > 78 for ln in rows)
        for line in rows:
            text = clean("".join(s["text"] for s in line["spans"]))
            # Ignore les lignes vides, parasites, et le bas de page (dernier 4,5 %).
            # bbox = « bounding box » (rectangle englobant) : (x0, y0, x1, y1) ; bbox[1] est le haut de la ligne.
            if not text or NOISE.match(text) or line["bbox"][1] > height * 0.955:
                continue
            lines.append(_Line(number, line["bbox"][0], line["bbox"][1], text,
                               0 if prose else _line_heading(line["spans"], text, two_columns)))
    # Ordre de lecture : colonne de gauche puis de droite (aide-mémoire), sinon de haut en bas.
    # Les arrondis de y regroupent les fragments d'une même ligne visuelle.
    if two_columns:
        # Clé de tri : d'abord « colonne de droite ? » (False avant True), puis la hauteur, puis la position horizontale.
        lines.sort(key=lambda ln: (ln.x > middle - 30, round(ln.y / 3), ln.x))
    else:
        lines.sort(key=lambda ln: (round(ln.y / 4), ln.x))
    # Réunir puces et numéros isolés avec leur texte.
    merged: list[_Line] = []
    for ln in lines:
        previous = merged[-1] if merged else None
        # re.fullmatch : la ligne entière doit correspondre au motif (ex. « 3. », « - », « o »).
        if previous and re.fullmatch(r"(\d{1,2}\.?|-|o)", previous.text.strip()) \
                and abs(previous.y - ln.y) < 6:
            # La ligne précédente n'est qu'un numéro ou une puce, sur la même hauteur : on les recolle.
            marker = previous.text.strip() if previous.text[0].isdigit() else "-"
            merged[-1] = _Line(ln.page, previous.x, ln.y, f"{marker} {ln.text}", max(previous.heading, ln.heading))
        elif previous and previous.heading and ln.heading == previous.heading and previous.page == ln.page \
                and 0 < ln.y - previous.y < 18 and abs(previous.x - ln.x) < 22 and not previous.text.endswith(":") \
                and not re.match(r"^\d", ln.text):
            # Titre écrit sur deux lignes : on le reconstitue en une seule.
            merged[-1] = _Line(ln.page, previous.x, ln.y, f"{previous.text} {ln.text}", ln.heading)
        else:
            merged.append(_Line(ln.page, ln.x, ln.y, BULLET.sub("- ", ln.text), ln.heading))
    return merged


def _sections(lines: list[_Line]) -> list[Extracted]:
    # Découpe le flux de lignes en sections : chaque titre ouvre une nouvelle section.
    out: list[Extracted] = []
    counters: dict[int, int] = {}       # numéro de section par page, pour des identifiants uniques
    chapter, title, body, start, skipping = "", "", [], 1, False

    # Fonction interne (définie dans _sections) : elle peut modifier « body » grâce au mot-clé nonlocal.
    def flush() -> None:
        # Termine la section en cours : la découpe en morceaux de MAX_CHARS au plus et l'ajoute au résultat.
        nonlocal body
        text = "\n".join(body).strip()
        body = []
        if skipping or len(text) < MIN_CHARS:
            return
        # Titre complet « chapitre > sous-titre », qui garde le contexte (ex. CORRECTIVE MAINTENANCE > NO FLOW).
        full = f"{chapter} > {title}" if title and chapter and title != chapter else (title or chapter)
        chunks, current = [], ""
        # Coupe entre deux lignes, jamais au milieu d'une ligne.
        for row in text.split("\n"):
            if current and len(current) + len(row) > MAX_CHARS:
                chunks.append(current)
                current = ""
            current += ("\n" if current else "") + row
        chunks.append(current)
        # Le compteur par page garantit des identifiants uniques : section_12_1, section_12_2...
        for chunk in chunks:
            counters[start] = counters.get(start, 0) + 1
            out.append(Extracted(start, f"section_{start}_{counters[start]}", "section", full.rstrip(" :"), chunk))

    # Parcours de toutes les lignes du document, dans l'ordre de lecture.
    for ln in lines:
        if ln.page != start and not ln.heading and body:      # une citation vise toujours une seule page
            flush()
            start = ln.page
        if ln.heading:
            flush()
            start = ln.page
            if ln.heading == 1:
                chapter, title = ln.text, ""
                # Les chapitres sans intérêt (sommaire, références, questions d'évaluation) sont ignorés.
                skipping = bool(SKIP_HEADINGS.match(ln.text))
            else:
                title = ln.text
                skipping = skipping or bool(SKIP_HEADINGS.match(ln.text))
        else:
            if not body:
                start = ln.page
            body.append(ln.text)
    flush()
    return out


def _tables(page: pymupdf.Page, number: int) -> list[Extracted]:
    # Tableaux détectés par PyMuPDF, convertis en lignes « cellule | cellule ».
    out = []
    # find_tables() : détection automatique des tableaux par PyMuPDF (d'après les traits et alignements).
    for i, found in enumerate(page.find_tables().tables, 1):
        # found.extract() renvoie le tableau sous forme de liste de lignes, chaque ligne étant une liste de cellules.
        rows = [[clean((c or "").replace("\n", " ")) for c in row] for row in found.extract()]
        rows = [r for r in rows if sum(bool(c) for c in r) >= 2]      # lignes avec au moins deux cellules remplies
        text = "\n".join(" | ".join(c for c in r if c) for r in rows)
        if len(rows) >= 2 and len(text) >= 80:
            # Un grand tableau est découpé en plusieurs extraits (table_<page>_<n>_2, _3...).
            for j in range(0, len(text), MAX_CHARS):
                suffix = f"_{j // MAX_CHARS + 1}" if j else ""
                out.append(Extracted(number, f"table_{number}_{i}{suffix}", "table", f"Tableau page {number}",
                                     text[j:j + MAX_CHARS]))
    return out


def _figures(page: pymupdf.Page, number: int, lines: list[_Line], with_ocr: bool) -> list[Extracted]:
    """Regroupe les images qui se touchent et capture le rendu, légendes et flèches comprises."""
    boxes = []
    # get_image_info() : liste des images de la page avec leur position (bbox).
    for info in page.get_image_info():
        # « & page.rect » : intersection avec la page (on coupe ce qui dépasse).
        rect = pymupdf.Rect(info["bbox"]) & page.rect
        # Ignore les icônes trop petites et les fonds de page pleine page.
        if rect.width < 90 or rect.height < 70 or rect.get_area() > page.rect.get_area() * 0.9:
            continue
        # Fusionne avec une boîte voisine (à 8 points près) : un schéma est souvent fait de plusieurs images.
        hit = next((b for b in boxes if b.intersects(rect + (-8, -8, 8, 8))), None)
        if hit is not None:
            # « |= » : agrandit la boîte existante pour qu'elle englobe aussi la nouvelle image.
            hit |= rect
        else:
            boxes.append(rect)
    out = []
    for i, rect in enumerate(boxes, 1):
        # Zone élargie pour inclure les étiquettes et flèches dessinées autour de l'image.
        area = (rect + (-70, -12, 70, 30)) & page.rect
        # get_pixmap(dpi=110, clip=area) : « photographie » cette zone de la page (rendu), à 110 points par pouce.
        pix = page.get_pixmap(dpi=110, clip=area)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        # thumbnail : réduit l'image (sans la déformer) pour qu'elle tienne dans 1024 x 1024 pixels.
        image.thumbnail((1024, 1024))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=82)
        # Mots du PDF situés dans la zone : étiquettes du schéma, sans passer par l'OCR.
        # get_text("words") : liste des mots avec leur rectangle ; on garde ceux dont le centre est dans la zone.
        words = [w for w in page.get_text("words") if area.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
        labels = clean(" ".join(w[4] for w in words))[:500]
        # Légende « Figure N ... » la plus proche, juste au-dessus ou en dessous de l'image.
        near = [ln for ln in lines if re.match(r"^figure \d", ln.text, re.IGNORECASE) and rect.y0 - 10 < ln.y < rect.y1 + 60]
        caption = min(near, key=lambda ln: abs(ln.x - rect.x0)).text if near else ""
        # Peu d'étiquettes lisibles : le texte est probablement dans l'image, on lance l'OCR.
        if with_ocr and len(labels) < 60:
            # chr(10) = caractère « retour à la ligne » ; remplacé par « ; » pour obtenir une seule ligne.
            labels = f"{labels} ; {clean(ocr(image).replace(chr(10), ' ; '))[:400]}"
        out.append(Extracted(number, f"figure_{number}_{i}", "figure", caption or f"Figure page {number}",
                             f"{caption}\nÉléments lisibles : {labels}".strip(), buffer.getvalue()))
    return out


# doc_type : type de document (module technique, aide-mémoire, corrigé formateur, spécification technique...),
# qui change certaines règles. with_ocr=False accélère les tests.
def extract(pdf: bytes, doc_type: str = "", with_ocr: bool = True) -> list[Extracted]:
    # Point d'entrée : extrait sections, tableaux, figures et pages scannées d'un PDF.
    elements: list[Extracted] = []
    all_lines: list[_Line] = []
    # pymupdf.open(stream=...) : ouvre le PDF depuis des octets en mémoire (pas besoin de fichier).
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        first_page = 1
        if doc_type == "module technique":                  # ignorer couverture, sommaire et introduction
            # Le contenu utile commence au chapitre « 1 Clinical Use » ; à défaut, à la page 6.
            first_page = next((i for i, p in enumerate(doc, 1)
                               if re.search(r"^\s*1\s+Clinical Use\s*$", p.get_text(), re.MULTILINE) and i > 3), 6)
        for number, page in enumerate(doc, 1):
            if number < first_page:
                continue
            # Une page sans aucun texte numérique est une page scannée (une simple image).
            if not page.get_text().strip():
                if with_ocr:                                # page scannée : OCR + image de la page
                    pix = page.get_pixmap(dpi=150)
                    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    text = ocr(image)
                    image.thumbnail((1024, 1024))
                    buffer = io.BytesIO()
                    image.save(buffer, "JPEG", quality=80)
                    if len(text) >= MIN_CHARS:
                        elements.append(Extracted(number, f"page_{number}", "ocr", f"Page scannée {number}",
                                                  text[:MAX_CHARS * 2], buffer.getvalue()))
                continue
            lines = _page_lines(page, number, two_columns=doc_type == "aide-mémoire")
            all_lines += lines
            # Pas de figures ni de tableaux sur les pages ignorées (sommaire, questions d'évaluation...).
            if not any(SKIP_HEADINGS.match(ln.text) for ln in lines if ln.heading == 1):
                elements += _figures(page, number, lines, with_ocr)
                # Seuls ces types de documents contiennent de vrais tableaux de données.
                if doc_type in ("spécification technique", "corrigé formateur"):
                    elements += _tables(page, number)
    # Les corrigés sont des tableaux action/résultat ; leurs lignes libres feraient doublon.
    return elements if doc_type == "corrigé formateur" else _sections(all_lines) + elements
