"""E-Mails (.eml) zerlegen: Kopf, Text, Anhänge (PDF und Bilder mit OCR, Office, HTML, Text),
weitergeleitete Mails."""

import email
import hashlib
import email.policy
import email.utils
import re

import html2text

import pymupdf

from . import pdf

BILD = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".bmp", ".webp"}
OFFICE = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"}
TEXT = {".txt", ".csv", ".md", ".ics", ".vcf", ".xml", ".json"}


def _html_zu_text(html: str) -> str:
    h = html2text.HTML2Text()
    h.ignore_images = True
    h.body_width = 0
    return h.handle(html).strip()


def _text(msg) -> str:
    teil = msg.get_body(preferencelist=("plain", "html"))
    if teil is None:
        return ""
    try:
        inhalt = teil.get_content()
    except Exception:
        inhalt = (teil.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if teil.get_content_type() == "text/html":
        inhalt = _html_zu_text(inhalt)
    return re.sub(r"\n{3,}", "\n\n", inhalt.replace("\r", "")).strip()


def _kopf(msg) -> dict:
    datum = None
    try:
        dt = email.utils.parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
        datum = dt.date().isoformat() if dt else None
    except Exception:
        pass
    return {
        "von": str(msg["From"] or "").strip(),
        "an": str(msg["To"] or "").strip(),
        "cc": str(msg["Cc"] or "").strip(),
        "betreff": " ".join(str(msg["Subject"] or "").split()),
        "datum": datum,
        "message_id": str(msg["Message-ID"] or "").strip(),
    }


def ist_werbung(msg, cfg) -> bool:
    if msg["List-Unsubscribe"] or str(msg["Precedence"] or "").lower() in ("bulk", "list", "junk"):
        return True
    von = str(msg["From"] or "").lower()
    return any(a.lower() in von for a in cfg["werbung"].get("absender", []))


def lesen(daten: bytes, cfg, ebene=0, ocr_erzwingen=False) -> dict:
    erg = {"kopf": {}, "text": "", "anhaenge": [], "werbung": False, "fehler": []}
    if not daten:
        erg["fehler"].append("empty")
        return erg
    try:
        msg = email.message_from_bytes(daten, policy=email.policy.default)
        erg["kopf"] = _kopf(msg)
        erg["text"] = _text(msg)
        erg["werbung"] = ist_werbung(msg, cfg)
    except Exception:
        erg["fehler"].append("corrupt")
        return erg
    if not erg["kopf"]["von"] and not erg["kopf"]["betreff"] and not erg["text"]:
        erg["fehler"].append("corrupt")
        return erg

    for nr, teil in _anhangsteile(msg):
        name = teil.get_filename() or ""
        ctype = teil.get_content_type()
        anh = {"nr": nr, "name": name or f"anhang-{nr}", "typ": ctype, "status": "ok"}
        try:
            if ctype == "message/rfc822" or name.lower().endswith(".eml"):
                if ctype == "message/rfc822":
                    inner = teil.get_payload()[0]
                    roh = inner.as_bytes()
                else:
                    roh = teil.get_payload(decode=True) or b""
                anh["sha256"] = _sha(roh)
                if ebene == 0:
                    innen = lesen(roh, cfg, ebene=1, ocr_erzwingen=ocr_erzwingen)
                    anh["mail"] = innen
                    if innen["fehler"]:
                        anh["status"] = "fehler"
            else:
                roh = teil.get_payload(decode=True) or b""
                anh["sha256"] = _sha(roh)
                _anhang_lesen(anh, roh, name, ctype, cfg, ocr_erzwingen, erg)
        except Exception:
            anh["status"] = "fehler"
        if anh["status"] == "fehlt":
            anh["groesse"] = _angegebene_groesse(teil)
        if anh["status"] == "fehler" and "attachment_failed" not in erg["fehler"]:
            erg["fehler"].append("attachment_failed")
        if anh["status"] == "fehlt" and "attachment_missing" not in erg["fehler"]:
            erg["fehler"].append("attachment_missing")
        erg["anhaenge"].append(anh)
    return erg


def _anhangsteile(msg):
    """(Nummer, Teil) je Anhang; eingebettete Bilder zählen nicht mit."""
    nr = 0
    for teil in msg.iter_attachments():
        if teil.get_content_disposition() == "inline" and teil.get_content_type().startswith("image/"):
            continue
        nr += 1
        yield nr, teil


def _angegebene_groesse(teil) -> int | None:
    """Größe laut Content-Disposition (size=…), z. B. bei Samsung-Mail, die den Inhalt nicht mitspeichert."""
    try:
        return int(teil.get_param("size", header="content-disposition"))
    except (TypeError, ValueError):
        return None


def angegebene_groessen(daten: bytes) -> dict:
    """{Anhang-Nr: angegebene Größe} für leere Anhänge, ohne die Anhänge zu lesen."""
    msg = email.message_from_bytes(daten, policy=email.policy.default)
    return {nr: _angegebene_groesse(teil) for nr, teil in _anhangsteile(msg)}


def _endung(name: str) -> str:
    return ("." + name.rsplit(".", 1)[1].lower()) if "." in name else ""


def _anhang_lesen(anh, roh, name, ctype, cfg, ocr_erzwingen, erg):
    """Text eines Anhangs nach anh["seiten"]. Status: ok | fehler | fehlt (0 Byte in der .eml) | nur_aufgefuehrt."""
    endung = _endung(name)
    ist_pdf = ctype == "application/pdf" or endung == ".pdf"
    ist_bild = ctype.startswith("image/") or endung in BILD
    if not roh:
        # Mail wurde ohne Anhangsinhalt exportiert: nichts zu lesen, bessere Fassung in „Prüfen“ hochladen
        anh["status"] = "fehlt" if (ist_pdf or ist_bild or endung in OFFICE) else "nur_aufgefuehrt"
        return
    if ist_bild and not ist_pdf:
        # Bild in eine PDF-Seite ohne Textebene wandeln, dann liest pdf.lesen es per OCR
        bild = pymupdf.open(stream=roh, filetype=(endung or ".jpg").lstrip("."))
        roh_pdf, ist_pdf = bild.convert_to_pdf(), True
    else:
        roh_pdf = roh
    if ist_pdf:
        p = pdf.lesen(roh_pdf, cfg, ocr_erzwingen=ocr_erzwingen)
        anh["seiten"], anh["fehler"] = p["seiten"], p["fehler"]
        if set(p["fehler"]) & {"empty", "corrupt", "encrypted", "no_text"}:
            anh["status"] = "fehler"
        elif "ocr_low" in p["fehler"] and "ocr_low" not in erg["fehler"]:
            erg["fehler"].append("ocr_low")
        return
    if endung in OFFICE:
        doc = pymupdf.open(stream=roh, filetype=endung.lstrip("."))
        anh["seiten"] = [{"text": s.get_text("text", sort=True).strip(), "qualitaet": "text", "konfidenz": None}
                         for s in doc]
    elif ctype == "text/html" or endung in (".html", ".htm"):
        anh["seiten"] = [{"text": _html_zu_text(roh.decode("utf-8", "replace")), "qualitaet": "text",
                          "konfidenz": None}]
    elif ctype.startswith("text/") or endung in TEXT:
        anh["seiten"] = [{"text": roh.decode("utf-8", "replace").strip(), "qualitaet": "text", "konfidenz": None}]
    else:
        anh["status"] = "nur_aufgefuehrt"  # z. B. zip, pkpass
        return
    for s in anh["seiten"]:
        if len(s["text"]) < 10:
            s["qualitaet"] = "leer"


def ersetzen(erg: dict, ersatz: dict, cfg):
    """Gescheiterte Anhänge durch hochgeladene Fassungen (nacharbeit/<id>/anhang-N.pdf) ersetzen.
    Die Nummer bleibt, damit die Zuordnung Mail-ID#Nummer erhalten bleibt."""
    for anh in erg["anhaenge"]:
        p = ersatz.get(anh["nr"])
        if not p:
            continue
        roh = p.read_bytes()
        r = pdf.lesen(roh, cfg)
        anh.update(seiten=r["seiten"], fehler=r["fehler"], status="nachbearbeitet",
                   ersatz=p.name, ersatz_sha256=_sha(roh))
        anh.pop("mail", None)
    fehler_neu(erg)


def fehler_neu(erg: dict):
    """attachment_failed/attachment_missing nach Änderungen an den Anhängen neu setzen."""
    erg["fehler"] = [f for f in erg["fehler"] if f not in ("attachment_failed", "attachment_missing")]
    if any(a["status"] == "fehler" for a in erg["anhaenge"]):
        erg["fehler"].append("attachment_failed")
    if any(a["status"] == "fehlt" for a in erg["anhaenge"]):
        erg["fehler"].append("attachment_missing")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()
