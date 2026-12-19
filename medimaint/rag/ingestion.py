"""Extraction PyMuPDF + OCR : sections, tableaux, figures et pages, avec provenance."""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

import pymupdf
from PIL import Image

HEADING_COLORS = {0x004167, 0x0A4067, 0x004166, 0x009290}
MAX_CHARS, MIN_CHARS = 1100, 40
# Pages sans valeur documentaire, ou réservées au jeu de test (questions d'évaluation).
SKIP_HEADINGS = re.compile(
    r"^(table of contents|abbreviations|nomenclature|introduction|references?( & alerts)?|disclaimer|acknowledg?ments|"
    r"materials summary|\d+ assessment questions|table des mati[eè]res|sommaire|remerciements|bibliographie|"
    r"r[eé]f[eé]rences)\b", re.IGNORECASE)
NOISE = re.compile(r"^(page \d+|nest360|bme/t job aid.*|biomedical engineer/technician education module.*|"
                   r"(january|february|april|august|june|december) 20\d\d|how it works|maintenance & repair|"
                   r"technical scenario .*\(\d of \d\)|comments:|#|\d{1,3})$", re.IGNORECASE)
BULLET = re.compile(r"^([\uf000-\uf0ff\u2022\u25cf\u2713\u25aa\u00b7]\s*|\u00fc\s+)")


@dataclass
class Extracted:
    page: int
    element_id: str
    kind: str            # section | table | figure | ocr
    title: str
    text: str
    image: bytes | None = None


@dataclass
class _Line:
    page: int
    x: float
    y: float
    text: str
    heading: int         # 0 = corps ; 1 = chapitre ; 2 = sous-titre


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return re.sub(r"[ \t\u200b]+", " ", text).strip()


@lru_cache
def _ocr_engine():
    import logging

    from rapidocr import RapidOCR
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return RapidOCR()


def ocr(image: Image.Image) -> str:
    import numpy as np
    result = _ocr_engine()(np.asarray(image.convert("RGB"))[:, :, ::-1].copy())
    pairs = zip(result.txts or (), result.scores or (), strict=False)
    return "\n".join(t for t, s in pairs if s > 0.6)


def _line_heading(spans: list[dict], text: str, aid: bool) -> int:
    first = next((s for s in spans if s["text"].strip()), spans[0])
    bold = any(k in first["font"] for k in ("Bold", "Black"))
    if re.match(r"^Annexe \d|^\d\. [A-ZÉ]", text) and first["size"] >= 15:   # titres de l'OMS, non gras
        return 1
    if not bold or first["color"] not in HEADING_COLORS or len(text) < 3:
        return 0
    if first["color"] == 0x004166:                      # actions en gras des corrigés
        return 0
    if aid:
        return 1 if re.match(r"(PREVENTIVE|CORRECTIVE) MAINT", text) or first["size"] >= 13 else 2
    return 1 if "Black" in first["font"] or first["size"] >= 13 or re.match(r"^\d+(\.\d+)? \D", text) else 2


def _page_lines(page: pymupdf.Page, number: int, two_columns: bool) -> list[_Line]:
    lines, height, middle = [], page.rect.height, page.rect.width / 2
    for block in page.get_text("dict")["blocks"]:
        rows = block.get("lines", ())
        # Un paragraphe d'introduction en couleur n'est pas un titre.
        prose = any(len("".join(s["text"] for s in ln["spans"])) > 78 for ln in rows)
        for line in rows:
            text = clean("".join(s["text"] for s in line["spans"]))
            if not text or NOISE.match(text) or line["bbox"][1] > height * 0.955:
                continue
            lines.append(_Line(number, line["bbox"][0], line["bbox"][1], text,
                               0 if prose else _line_heading(line["spans"], text, two_columns)))
    if two_columns:
        lines.sort(key=lambda ln: (ln.x > middle - 30, round(ln.y / 3), ln.x))
    else:
        lines.sort(key=lambda ln: (round(ln.y / 4), ln.x))
    # Réunir puces et numéros isolés avec leur texte.
    merged: list[_Line] = []
    for ln in lines:
        previous = merged[-1] if merged else None
        if previous and re.fullmatch(r"(\d{1,2}\.?|-|o)", previous.text.strip()) \
                and abs(previous.y - ln.y) < 6:
            marker = previous.text.strip() if previous.text[0].isdigit() else "-"
            merged[-1] = _Line(ln.page, previous.x, ln.y, f"{marker} {ln.text}", max(previous.heading, ln.heading))
        elif previous and previous.heading and ln.heading == previous.heading and previous.page == ln.page \
                and 0 < ln.y - previous.y < 18 and abs(previous.x - ln.x) < 22 and not previous.text.endswith(":") \
                and not re.match(r"^\d", ln.text):
            merged[-1] = _Line(ln.page, previous.x, ln.y, f"{previous.text} {ln.text}", ln.heading)
        else:
            merged.append(_Line(ln.page, ln.x, ln.y, BULLET.sub("- ", ln.text), ln.heading))
    return merged


def _sections(lines: list[_Line]) -> list[Extracted]:
    out: list[Extracted] = []
    counters: dict[int, int] = {}
    chapter, title, body, start, skipping = "", "", [], 1, False

    def flush() -> None:
        nonlocal body
        text = "\n".join(body).strip()
        body = []
        if skipping or len(text) < MIN_CHARS:
            return
        full = f"{chapter} > {title}" if title and chapter and title != chapter else (title or chapter)
        chunks, current = [], ""
        for row in text.split("\n"):
            if current and len(current) + len(row) > MAX_CHARS:
                chunks.append(current)
                current = ""
            current += ("\n" if current else "") + row
        chunks.append(current)
        for chunk in chunks:
            counters[start] = counters.get(start, 0) + 1
            out.append(Extracted(start, f"section_{start}_{counters[start]}", "section", full.rstrip(" :"), chunk))

    for ln in lines:
        if ln.page != start and not ln.heading and body:      # une citation vise toujours une seule page
            flush()
            start = ln.page
        if ln.heading:
            flush()
            start = ln.page
            if ln.heading == 1:
                chapter, title = ln.text, ""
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
    out = []
    for i, found in enumerate(page.find_tables().tables, 1):
        rows = [[clean((c or "").replace("\n", " ")) for c in row] for row in found.extract()]
        rows = [r for r in rows if sum(bool(c) for c in r) >= 2]
        text = "\n".join(" | ".join(c for c in r if c) for r in rows)
        if len(rows) >= 2 and len(text) >= 80:
            for j in range(0, len(text), MAX_CHARS):
                suffix = f"_{j // MAX_CHARS + 1}" if j else ""
                out.append(Extracted(number, f"table_{number}_{i}{suffix}", "table", f"Tableau page {number}",
                                     text[j:j + MAX_CHARS]))
    return out


def _figures(page: pymupdf.Page, number: int, lines: list[_Line], with_ocr: bool) -> list[Extracted]:
    """Regroupe les images qui se touchent et capture le rendu, légendes et flèches comprises."""
    boxes = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"]) & page.rect
        if rect.width < 90 or rect.height < 70 or rect.get_area() > page.rect.get_area() * 0.9:
            continue
        hit = next((b for b in boxes if b.intersects(rect + (-8, -8, 8, 8))), None)
        if hit is not None:
            hit |= rect
        else:
            boxes.append(rect)
    out = []
    for i, rect in enumerate(boxes, 1):
        area = (rect + (-70, -12, 70, 30)) & page.rect
        pix = page.get_pixmap(dpi=110, clip=area)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        image.thumbnail((1024, 1024))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=82)
        words = [w for w in page.get_text("words") if area.contains(pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
        labels = clean(" ".join(w[4] for w in words))[:500]
        near = [ln for ln in lines if re.match(r"^figure \d", ln.text, re.IGNORECASE) and rect.y0 - 10 < ln.y < rect.y1 + 60]
        caption = min(near, key=lambda ln: abs(ln.x - rect.x0)).text if near else ""
        if with_ocr and len(labels) < 60:
            labels = f"{labels} ; {clean(ocr(image).replace(chr(10), ' ; '))[:400]}"
        out.append(Extracted(number, f"figure_{number}_{i}", "figure", caption or f"Figure page {number}",
                             f"{caption}\nÉléments lisibles : {labels}".strip(), buffer.getvalue()))
    return out


def extract(pdf: bytes, doc_type: str = "", with_ocr: bool = True) -> list[Extracted]:
    elements: list[Extracted] = []
    all_lines: list[_Line] = []
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        first_page = 1
        if doc_type == "module technique":                  # ignorer couverture, sommaire et introduction
            first_page = next((i for i, p in enumerate(doc, 1)
                               if re.search(r"^\s*1\s+Clinical Use\s*$", p.get_text(), re.MULTILINE) and i > 3), 6)
        for number, page in enumerate(doc, 1):
            if number < first_page:
                continue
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
            if not any(SKIP_HEADINGS.match(ln.text) for ln in lines if ln.heading == 1):
                elements += _figures(page, number, lines, with_ocr)
                if doc_type in ("spécification technique", "corrigé formateur"):
                    elements += _tables(page, number)
    # Les corrigés sont des tableaux action/résultat ; leurs lignes libres feraient doublon.
    return elements if doc_type == "corrigé formateur" else _sections(all_lines) + elements
