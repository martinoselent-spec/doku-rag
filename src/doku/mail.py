"""E-Mails (.eml) zerlegen: Kopf, Text, PDF-Anhänge (inkl. OCR), weitergeleitete Mails."""

import email
import hashlib
import email.policy
import email.utils
import re

import html2text

from . import pdf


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

    nr = 0
    for teil in msg.iter_attachments():
        name = teil.get_filename() or ""
        ctype = teil.get_content_type()
        if teil.get_content_disposition() == "inline" and ctype.startswith("image/"):
            continue
        nr += 1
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
            elif ctype == "application/pdf" or name.lower().endswith(".pdf"):
                roh = teil.get_payload(decode=True) or b""
                anh["sha256"] = _sha(roh)
                p = pdf.lesen(roh, cfg, ocr_erzwingen=ocr_erzwingen)
                anh["seiten"] = p["seiten"]
                anh["fehler"] = p["fehler"]
                if set(p["fehler"]) & {"empty", "corrupt", "encrypted", "no_text"}:
                    anh["status"] = "fehler"
                elif "ocr_low" in p["fehler"] and "ocr_low" not in erg["fehler"]:
                    erg["fehler"].append("ocr_low")
            else:
                roh = teil.get_payload(decode=True) or b""
                anh["sha256"] = _sha(roh)
                anh["status"] = "nur_aufgefuehrt"
        except Exception:
            anh["status"] = "fehler"
        if anh["status"] == "fehler" and "attachment_failed" not in erg["fehler"]:
            erg["fehler"].append("attachment_failed")
        erg["anhaenge"].append(anh)
    return erg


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
    erg["fehler"] = [f for f in erg["fehler"] if f != "attachment_failed"]
    if any(a["status"] == "fehler" for a in erg["anhaenge"]):
        erg["fehler"].append("attachment_failed")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()
