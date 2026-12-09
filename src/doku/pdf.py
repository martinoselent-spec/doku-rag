"""PDF lesen: Text je Seite, OCR (Tesseract) nur für Seiten mit zu wenig/schlechtem Text."""

import csv
import io
import re
import subprocess
import tempfile

import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)

ECHT = re.compile(r"[0-9A-Za-zÄÖÜäöüß]")


def _echte_zeichen(text: str) -> int:
    return len(ECHT.findall(text))


def _salat(text: str) -> bool:
    """Viel Zeichensalat (kaputte Schriftkodierung) -> Text unbrauchbar."""
    sichtbar = [c for c in text if not c.isspace()]
    if len(sichtbar) < 20:
        return False
    schlecht = sum(1 for c in sichtbar if c == "�" or ord(c) < 32
                   or (not c.isalnum() and c not in ".,;:-–/()€%&@'\"!?+*#§_=<>[]"))
    return schlecht / len(sichtbar) > 0.3


def _ocr_seite(seite, cfg, dpi=None, sprachen=None):
    ocr = cfg["ocr"]
    pix = seite.get_pixmap(dpi=dpi or ocr["dpi"], colorspace=pymupdf.csGRAY)
    with tempfile.NamedTemporaryFile(suffix=".png", dir=cfg.arbeit) as f:
        pix.save(f.name)
        p = subprocess.run(
            ["tesseract", f.name, "stdout", "-l", sprachen or ocr["sprachen"], "--psm", "3", "tsv"],
            capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        return "", 0.0
    zeilen, konf = {}, []
    for r in csv.DictReader(io.StringIO(p.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        wort = (r.get("text") or "").strip()
        if not wort or float(r.get("conf") or -1) < 0:
            continue
        konf.append(float(r["conf"]))
        key = (int(r["block_num"]), int(r["par_num"]), int(r["line_num"]))
        zeilen.setdefault(key, []).append(wort)
    text, letzter = [], None
    for key in sorted(zeilen):
        if letzter and key[:2] != letzter[:2]:
            text.append("")  # Absatz
        text.append(" ".join(zeilen[key]))
        letzter = key
    return "\n".join(text), (sum(konf) / len(konf) if konf else 0.0)


def lesen(daten: bytes, cfg, ocr_erzwingen=False, dpi=None, sprachen=None) -> dict:
    """Ergebnis: {"seiten": [{"text", "qualitaet", "konfidenz"}], "fehler": [...]}"""
    erg = {"seiten": [], "fehler": []}
    if not daten:
        erg["fehler"].append("empty")
        return erg
    if b"%%EOF" not in daten[-2048:]:
        erg["fehler"].append("truncated")
    try:
        doc = pymupdf.open(stream=daten, filetype="pdf")
    except Exception:
        erg["fehler"].append("corrupt")
        return erg
    if doc.needs_pass:
        erg["fehler"].append("encrypted")
        return erg
    min_z = cfg["ocr"]["min_zeichen"]
    for seite in doc:
        try:
            text = seite.get_text("text", sort=True).strip()
        except Exception:
            text = ""
        if ocr_erzwingen or _echte_zeichen(text) < min_z or _salat(text):
            ocr_text, konf = _ocr_seite(seite, cfg, dpi, sprachen)
            if _echte_zeichen(ocr_text) > _echte_zeichen(text) or _salat(text):
                text = ocr_text.strip()
                q = "ocr" if _echte_zeichen(text) >= 10 else "leer"
                erg["seiten"].append({"text": text, "qualitaet": q, "konfidenz": round(konf)})
                continue
        q = "text" if _echte_zeichen(text) >= 10 else "leer"
        erg["seiten"].append({"text": text, "qualitaet": q, "konfidenz": None})
    if not erg["seiten"] or all(s["qualitaet"] == "leer" for s in erg["seiten"]):
        erg["fehler"].append("no_text")
    elif any(s["qualitaet"] == "ocr" and s["konfidenz"] < cfg["ocr"]["min_konfidenz"]
             for s in erg["seiten"]):
        erg["fehler"].append("ocr_low")
    return erg
