"""Felder (Absender, Empfänger, Datum, Betreff) und Thema per Regeln bestimmen. Kein LLM."""

import re
import unicodedata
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
    return d if date(1990, 1, 1) <= d <= date(2099, 12, 31) else None


def datums_treffer(text: str) -> list[tuple[date, int, int]]:
    """Alle Daten im Text mit Position: (Datum, Anfang, Ende), nach Position geordnet."""
    gef = []
    for m in D_NUM.finditer(text):
        gef.append((_datum(m[3], m[2], m[1]), m.start(), m.end()))
    for m in D_TXT.finditer(text):
        gef.append((_datum(m[3], MONATE[m[2].lower()], m[1]), m.start(), m.end()))
    for m in D_ISO.finditer(text):
        gef.append((_datum(m[1], m[2], m[3]), m.start(), m.end()))
    return sorted(t for t in gef if t[0])


def daten_im_text(text: str, grenze: date | None = None):
    grenze = grenze or date.today() + timedelta(days=60)
    return [d for d, _, _ in datums_treffer(text) if d <= grenze]


# Datum des Schreibens: "Datum: 03.12.2026", "Rechnungsdatum 03.12.2026", "Musterstadt, den 03.12.2026"
# oder ein Datum allein in der Zeile
DATUM_LABEL = re.compile(r"(?:datum|date|erstellt\s+am|ausgestellt\s+am)\s*:?\s*$", re.I)
DATUM_ORT = re.compile(r"^(?:\s*|[A-ZÄÖÜ][\w .()/-]{1,40},\s*)(?:den\s+|am\s+)?$")
# Daten in diesem Umfeld sind Fristen, Beginn- oder Ablauftermine, nicht das Datum des Schreibens
FRIST_WORT = re.compile(r"(?:\b(?:bis|ab|zum|ende|endet|vor)\b|gültig|gueltig|fällig|faellig|frist|spätestens|"
                        r"spaetestens|beginn|ablauf|laufzeit|termin|wirksam|zahlbar|bezahl|überweis|einzug|"
                        r"abbuchung|lastschrift|vorlage)[^\n]{0,25}$", re.I)


def datum_schreiben(kopf: str, grenze: date) -> tuple[date | None, bool]:
    """Datum eines Briefs aus dem Kopf. Gibt (Datum, unsicher) zurück.

    Ein Datum nach der Grenze (heute bzw. Änderungszeit der Datei) kann nicht das Datum des Schreibens sein;
    meist ist es eine Frist oder ein Beginn („Beitrag ab 01.01.2027“), manchmal ein Lesefehler. Vorrang hat ein
    markiertes Datum („Datum:“, „Ort, den …“, Datum allein in der Zeile), sonst das späteste Datum, das nicht nach
    einer Frist aussieht, sonst das späteste überhaupt. Unsicher (-> Prüfen) ist es, wenn ein Datum nach der Grenze
    verworfen wurde und kein markiertes Datum da ist, oder wenn nur Fristdaten übrig bleiben."""
    markiert, normal, frist, zukunft = [], [], [], False
    for d, a, e in datums_treffer(kopf):
        if d > grenze:
            zukunft = True
            continue
        zeile_vor = kopf[kopf.rfind("\n", 0, a) + 1:a]
        zeile_nach = kopf[e:(kopf.find("\n", e) + 1 or len(kopf) + 1) - 1]
        if FRIST_WORT.search(zeile_vor):
            frist.append(d)
        elif DATUM_LABEL.search(zeile_vor) or (DATUM_ORT.match(zeile_vor) and not zeile_nach.strip()):
            markiert.append(d)
        else:
            normal.append(d)
    if markiert:
        return max(markiert), False
    if normal:
        return max(normal), zukunft
    if frist:
        return max(frist), True
    return None, zukunft


ANREDE = re.compile(r"^(Sehr geehrte|Guten Tag|Hallo|Liebe[rs]?\s)", re.I)
DOKUMENTART = re.compile(
    r"^(?:Ihre?\s+|Unsere?\s+)?(?:Rechnung|Bescheid|Kontoauszug|Mitteilung|Bescheinigung|Abrechnung|Vertrag|"
    r"Mahnung|Zahlungserinnerung|Erinnerung|Information|Bestätigung|Antrag|Kündigung|Auftragsbestätigung|"
    r"Gutschrift|\w*abrechnung|\w*bescheinigung|Beitragsrechnung|Nachtrag|Versicherungsschein|Benachrichtigung|"
    r"Angebot|Änderung)\b", re.I)
REFERENZ = re.compile(r"^[\w .-]{0,30}(?:nummer|nr\.?|zeichen|datum|telefon|fax|e-mail|seite)\s*:", re.I)


def _betreff_tauglich(z: str) -> bool:
    """Kein Datum, keine Referenz-/Kontaktzeile, genug Buchstaben."""
    if not 4 <= len(z) <= 140 or REFERENZ.match(z) or D_NUM.fullmatch(z.split()[-1]):
        return 0
    if re.match(r"^(Seite|Page)\s+\d", z, re.I) or "@" in z or PLZ.search(z):
        return 0
    return len(re.findall(r"[A-Za-zÄÖÜäöüß]", z)) >= 0.5 * len(z)


def _zeilen(text, n):
    return [z.strip() for z in text.splitlines() if z.strip()][:n]


def brief_felder(text: str, dateiname: str, eigene: list[str] = (), stand: date | None = None) -> tuple[dict, list]:
    """Felder aus der ersten Seite eines Briefs. Gibt (felder, zu_pruefen) zurück.
    stand: Änderungszeit der Originaldatei (obere Grenze für das Datum)."""
    f, pruefen = {}, []
    text = unicodedata.normalize("NFKC", text)  # Ligaturen aus PDFs: "Betreﬀ" -> "Betreff"
    kopf = _zeilen(text, 40)

    # Datum: im Briefkopf (siehe datum_schreiben), sonst auf der Seite, sonst Dateiname. Nie nach der Grenze:
    # heute bzw. Änderungszeit der Datei (ein Schreiben ist nicht jünger als sein Scan).
    grenze = min(date.today(), stand) if stand and stand >= date(1990, 1, 1) else date.today()
    d, unsicher = datum_schreiben("\n".join(kopf), grenze)
    if not d:
        d, unsicher2 = datum_schreiben(text, grenze)
        unsicher = unsicher or unsicher2
    if not d and grenze < date.today():  # Änderungszeit der Datei passt nicht (z. B. alte Zeit beim Kopieren)
        d = datum_schreiben("\n".join(kopf), date.today())[0] or datum_schreiben(text, date.today())[0]
        unsicher = True
    if d:
        f["datum"] = d.isoformat()
        if unsicher:
            pruefen.append("datum")
    else:
        m = D_DATEI.search(dateiname)
        dd = _datum(m[1], m[2], m[3]) if m else None
        if not dd and (mm := D_MONAT.search("\n".join(kopf))):
            dd = _datum(mm[2], MONATE[mm[1].lower()], 1)  # "September 2026"
        if dd and dd <= grenze:
            f["datum"] = dd.isoformat()
        pruefen.append("datum")

    # Betreff: Zeile mit "Betreff"/"Betr.", sonst Zeile(n) vor der Anrede, sonst eine Zeile,
    # die mit einer Dokumentart beginnt ("Ihre Rechnung …", "Bescheid über …")
    for i, z in enumerate(kopf):
        m = re.match(r"^(?:Betreff\b|Betrifft\b|Betr(?:\.|\s*:))\s*:?\s*(.*)$", z, re.I) \
            or re.match(r"^.*\sBetreff\s*:\s*(.*)$", z, re.I)
        if m and (m[1] or i + 1 < len(kopf)):
            f["betreff"] = m[1] or kopf[i + 1]
            break
    alle = _zeilen(text, 120)
    if not f.get("betreff"):
        for i, z in enumerate(alle):
            if ANREDE.match(z):
                for kand in reversed(alle[max(0, i - 3):i]):
                    if _betreff_tauglich(kand):
                        f["betreff"] = kand
                        break
                break
    if not f.get("betreff"):
        for z in kopf:
            if DOKUMENTART.match(z) and _betreff_tauglich(z):
                f["betreff"] = z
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


def _trifft(wort: str, text: str) -> int:
    """Kurze Wörter (bis 3 Zeichen, z. B. "ING", "TK", "Gas") nur als ganzes Wort,
    längere auch als Teil eines Wortes ("Volksbank", "Zahnarzt"). Liefert die Anzahl Treffer (höchstens 3)."""
    w = wort.strip().lower()
    if not w:
        return 0
    if len(w) <= 3:
        return min(3, len(re.findall(r"(?<![a-zäöüß0-9])" + re.escape(w) + r"(?![a-zäöüß0-9])", text)))
    return min(3, text.count(w))


def thema(themen: dict, absender: str, text: str, betreff: str = "") -> str:
    """Punkte je Thema: Absender-Treffer 5, je Vorkommen eines Stichworts im Text 1 (höchstens 3),
    Stichwort im Betreff 2 extra, Absendername im Text 1.
    Kein klarer Sieger -> Unsortiert."""
    absender, text, betreff = (absender or "").lower(), (text or "").lower(), (betreff or "").lower()
    punkte = {}
    for name, regel in themen.items():
        p = sum(5 for a in regel.get("absender", []) if _trifft(a, absender))
        p += sum(_trifft(s, text) + 2 * bool(_trifft(s, betreff)) for s in regel.get("stichwoerter", []))
        p += sum(1 for a in regel.get("absender", []) if len(a.strip()) > 3 and _trifft(a, text))
        if p:
            punkte[name] = p
    if not punkte:
        return "Unsortiert"
    best = sorted(punkte.items(), key=lambda kv: -kv[1])
    if len(best) > 1 and best[0][1] == best[1][1]:
        return "Unsortiert"
    return best[0][0]
