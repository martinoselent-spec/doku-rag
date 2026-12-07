"""Felder (Absender, Empfänger, Datum, Betreff) und Thema per Regeln bestimmen. Kein LLM."""

import re
from datetime import date, timedelta

MONATE = {"januar": 1, "jan": 1, "februar": 2, "feb": 2, "märz": 3, "maerz": 3, "mär": 3,
          "april": 4, "apr": 4, "mai": 5, "juni": 6, "jun": 6, "juli": 7, "jul": 7,
          "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "oktober": 10,
          "okt": 10, "november": 11, "nov": 11, "dezember": 12, "dez": 12}

D_NUM = re.compile(r"(?<!\d)(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})(?!\d)")
D_TXT = re.compile(r"(?<!\d)(\d{1,2})\.?\s+(" + "|".join(MONATE) + r")\.?\s+(\d{4})", re.I)
D_ISO = re.compile(r"(?<!\d)((?:19|20)\d\d)-(\d\d)-(\d\d)(?!\d)")
D_DATEI = re.compile(r"(?<!\d)((?:19|20)\d\d)(\d\d)(\d\d)(?!\d)")
PLZ = re.compile(r"(?<!\d)\d{5}(?!\d)\s+\w")
TRENNER = re.compile(r"[·•|]|,\s|\s[–-]\s")
FIRMA = re.compile(r"\b(GmbH|AG|SE|KG|S\.A\.|e\.\s?V\.|Bank|Sparkasse|Versicherung\w*|Kasse|Amt|"
                   r"Landesamt|Finanzamt|Gericht|Stadtwerke|Inkasso)\b")
# Firmenname = bis zu 3 großgeschriebene Wörter vor dem Rechtsform-/Behördenwort
FIRMA_NAME = re.compile(r"(?:[A-ZÄÖÜ][\w&.\-]*\s+){0,3}" + FIRMA.pattern
                        + r"(?:\s+(?:AG|AB|SE|GmbH|KG|S\.A\.))?")
STRASSE = re.compile(r"\s+\S*(?:str\.|(?:straße|strasse|weg|platz|allee|postfach)\b).*$", re.I)
D_MONAT = re.compile(r"\b(" + "|".join(k for k in MONATE if len(k) > 4) + r")\s+((?:19|20)\d\d)\b", re.I)


def _datum(j, m, t):
    j = int(j)
    if j < 100:
        j += 2000 if j < 50 else 1900
    try:
        d = date(j, int(m), int(t))
    except ValueError:
        return None
    return d if date(1990, 1, 1) <= d <= date.today() + timedelta(days=60) else None


def daten_im_text(text: str):
    gef = []
    for m in D_NUM.finditer(text):
        gef.append(_datum(m[3], m[2], m[1]))
    for m in D_TXT.finditer(text):
        gef.append(_datum(m[3], MONATE[m[2].lower()], m[1]))
    for m in D_ISO.finditer(text):
        gef.append(_datum(m[1], m[2], m[3]))
    return [d for d in gef if d]


def _zeilen(text, n):
    return [z.strip() for z in text.splitlines() if z.strip()][:n]


def brief_felder(text: str, dateiname: str, eigene: list[str] = ()) -> tuple[dict, list]:
    """Felder aus der ersten Seite eines Briefs. Gibt (felder, zu_pruefen) zurück."""
    f, pruefen = {}, []
    kopf = _zeilen(text, 40)

    # Datum: spätestes plausibles Datum im Briefkopf, sonst auf der Seite, sonst Dateiname
    d = daten_im_text("\n".join(kopf)) or daten_im_text(text)
    if d:
        f["datum"] = max(d).isoformat()
    else:
        m = D_DATEI.search(dateiname)
        dd = _datum(m[1], m[2], m[3]) if m else None
        if not dd and (mm := D_MONAT.search("\n".join(kopf))):
            dd = _datum(mm[2], MONATE[mm[1].lower()], 1)  # "September 2026"
        if dd:
            f["datum"] = dd.isoformat()
        pruefen.append("datum")

    # Betreff: Zeile mit "Betreff"/"Betr.", sonst Zeile vor "Sehr geehrte"
    for i, z in enumerate(kopf):
        m = re.match(r"^(?:Betreff|Betr\.?)\s*:?\s*(.*)$", z, re.I)
        if m:
            f["betreff"] = m[1] or (kopf[i + 1] if i + 1 < len(kopf) else "")
            break
    if not f.get("betreff"):
        alle = _zeilen(text, 80)
        for i, z in enumerate(alle):
            if re.match(r"^(Sehr geehrte|Guten Tag|Hallo|Liebe[rs]?\s)", z, re.I) and i > 0:
                kand = alle[i - 1]
                if 4 <= len(kand) <= 140 and not D_NUM.fullmatch(kand.split()[-1] if kand.split() else ""):
                    f["betreff"] = kand
                break
    if not f.get("betreff"):
        pruefen.append("betreff")

    # Absender: Rücksendezeile über der Anschrift ("Firma · Straße 1 · 12345 Ort")
    eigen = [e.lower() for e in eigene]
    for z in kopf[:25]:
        if PLZ.search(z) and TRENNER.search(z) and len(z) < 150:
            teil = re.split(r"\s*[·•|,]\s*|\s+[–-]\s+", z)[0].strip(" !-")
            teil = STRASSE.sub("", teil).strip()
            if len(teil) >= 3 and not teil[0].isdigit():
                f["absender"] = teil
                break
    if not f.get("absender"):
        # erste Zeile im Kopf, die nach Firma/Behörde aussieht und nicht man selbst ist
        for z in kopf[:15]:
            m = FIRMA_NAME.search(z)
            if m and not any(e in z.lower() for e in eigen) and len(z) < 120:
                f["absender"] = m[0].strip()
                break
    if not f.get("absender"):
        pruefen.append("absender")

    # Empfänger: Zeile nach "Herrn"/"Frau" im Anschriftenfeld
    for i, z in enumerate(kopf[:30]):
        m = re.match(r"^(Herrn?|Frau)\b\s*(.*)$", z)
        if m:
            name = m[2] or (kopf[i + 1] if i + 1 < len(kopf) else "")
            if name and len(name) < 60:
                f["empfaenger"] = (m[1] + " " + name).strip()
            break
    if not f.get("empfaenger"):
        # eigener Name (config.toml: eigene_namen) im Anschriftenfeld, sofern nicht Absender
        ab = (f.get("absender") or "").lower()
        for z in kopf[:30]:
            for e in eigene:
                if e.lower() in z.lower() and e.lower() not in ab and not (PLZ.search(z) and TRENNER.search(z)):
                    f["empfaenger"] = e
                    break
            if f.get("empfaenger"):
                break
    if not f.get("empfaenger"):
        pruefen.append("empfaenger")
    return f, pruefen


def mail_felder(kopf: dict) -> tuple[dict, list]:
    f = {"absender": kopf.get("von"), "empfaenger": kopf.get("an"),
         "datum": kopf.get("datum"), "betreff": kopf.get("betreff")}
    pruefen = [k for k, v in f.items() if not v]
    return {k: v for k, v in f.items() if v}, pruefen


def thema(themen: dict, absender: str, text: str) -> str:
    absender, text = (absender or "").lower(), (text or "").lower()
    punkte = {}
    for name, regel in themen.items():
        p = sum(3 for a in regel.get("absender", []) if a.lower() in absender)
        p += sum(1 for s in regel.get("stichwoerter", []) if s.lower() in text)
        p += sum(1 for a in regel.get("absender", []) if a.strip() and re.search(r"\b" + re.escape(a.strip().lower()) + r"\b", text))
        if p:
            punkte[name] = p
    if not punkte:
        return "Unsortiert"
    best = sorted(punkte.items(), key=lambda kv: -kv[1])
    if len(best) > 1 and best[0][1] == best[1][1]:
        return "Unsortiert"
    return best[0][0]
