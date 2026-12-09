"""Modul 2, Normalisierung: Werte aus dem Text in eine feste Form bringen. Nur Regeln, kein LLM.

Arten: datum, frist, betrag (+ waehrung), iban, kennung (Kunden-, Vertrags-, Versicherungsnummer,
Aktenzeichen …), telefon. Jeder Wert hat Rohwert, Normalwert und Fundstelle (Quelle + Seite).
Nicht eindeutige Werte bekommen `pruefen: true`, einen Grund und, wo möglich, `optionen`.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from .felder import MONATE

MONATE_EN = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
             "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
_MON = {**MONATE, **MONATE_EN}

D_NUM = re.compile(r"(?<![\d.,/])(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})(?!\d|[.,]\d)")
D_TXT = re.compile(r"(?<!\d)(\d{1,2})\.?\s+(" + "|".join(sorted(_MON, key=len, reverse=True))
                   + r")\.?\s+(\d{4})(?!\d)", re.I)
D_ISO = re.compile(r"(?<![\d.])((?:19|20)\d\d)-(\d\d)-(\d\d)(?!\d)")
D_SLASH = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})(?![\d/])")

FRIST_VOR = re.compile(
    r"(?:\bbis\s+(?:zum|spätestens(?:\s+zum|\s+am)?|einschließlich)?|\bspätestens\s+(?:bis\s+)?(?:zum|am)?|"
    r"\bFrist\w*\s+(?:bis\s+)?(?:zum|am)?|\bfällig\s*(?:am|zum|bis)?|\bZahlungsziel\s*:?|\bzahlbar\s+bis(?:\s+zum)?|"
    r"\bAblauf\s+(?:am|zum)?|\bEinspruch\w*\s+bis(?:\s+zum)?)\s*:?\s*$", re.I)
FRIST_REL = re.compile(
    r"\b(?:innerhalb|binnen)\s+(?:von\s+)?(?:eines|einem|einer|zwei|drei|vier|sechs|acht|\d{1,3})\s+"
    r"(?:Monats?|Monaten|Wochen?|Werktagen|Tagen?|Kalendertagen)\b[^.\n]{0,80}", re.I)

WAEHRUNG = {"€": "EUR", "eur": "EUR", "euro": "EUR", "$": "USD", "us$": "USD", "usd": "USD",
            "chf": "CHF", "£": "GBP", "gbp": "GBP"}
_CUR = r"(?:€|EUR\b|Euro\b|EURO\b|US\$|\$|USD\b|CHF\b|GBP\b|£)"
_ZAHL = r"[-−]?\s?\d{1,3}(?:(?:[.']|\s(?=\d{3}[,.]))\d{3})*(?:[.,](?:\d{1,3}|--?))?(?![\d]|[.,]\d)|[-−]?\d+(?:[.,](?:\d{1,2}|--?))?(?![\d]|[.,]\d)"
BETRAG = re.compile(rf"(?<![\w.,])(?:({_CUR})\s?({_ZAHL})|({_ZAHL})\s?({_CUR}))", re.I)

IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,3})?)\b")
IBAN_LAENGE = dict((x[:2], int(x[2:])) for x in (
    "AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BR29 CH21 CR22 CY28 CZ24 DE22 DK18 DO28 EE20 ES24 FI18 "
    "FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HR21 HU28 IE22 IL23 IS26 IT27 JO30 KW30 KZ20 LB28 LI21 LT20 "
    "LU20 LV21 MC27 MD24 ME22 MK19 MR27 MT31 MU30 NL18 NO15 PK24 PL28 PS29 PT25 QA29 RO24 RS22 SA24 SE24 "
    "SI19 SK24 SM27 TN24 TR26 UA29 VG24 XK20").split())

KENNUNG = {
    "kundennummer": r"Kunden[-\s]?(?:nummer|nr\.?)|Kd\.?[-\s]?Nr\.?",
    "vertragsnummer": r"Vertrags[-\s]?(?:nummer|nr\.?)",
    "versicherungsnummer": r"Versicherungs[-\s]?(?:schein[-\s]?)?(?:nummer|nr\.?)|Policen[-\s]?(?:nummer|nr\.?)"
                           r"|Vers\.[-\s]?Nr\.?|Versicherungsschein\s+Nr\.?",
    "versichertennummer": r"Versicherten[-\s]?(?:nummer|nr\.?)",
    "schadennummer": r"Schaden[-\s]?(?:nummer|nr\.?)",
    "aktenzeichen": r"Aktenzeichen|Az\.|Geschäftszeichen|Ihr Zeichen|Unser Zeichen",
    "rechnungsnummer": r"Rechnungs[-\s]?(?:nummer|nr\.?)|Rg\.[-\s]?Nr\.?",
    "steuer-id": r"Steuer[-\s]?ID|(?:Steuerliche\s+)?Identifikationsnummer|IdNr\.?",
    "steuernummer": r"Steuer[-\s]?(?:nummer|nr\.?)|St\.[-\s]?Nr\.?",
    "mitgliedsnummer": r"Mitglieds[-\s]?(?:nummer|nr\.?)",
    "kontonummer": r"Konto[-\s]?(?:nummer|nr\.?)",
}
KENNUNG_RE = re.compile(r"(?<![\w-])(" + "|".join(f"(?P<{k.replace('-', '_')}>{v})" for k, v in KENNUNG.items())
                        + r")\s*[:.]?\s*(?:ist\s+)?", re.I)
_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9./-]*")

TELEFON = re.compile(r"(?<![\w])(Tel(?:efon)?|Fon|Phone|Mobil|Handy|Fax|Telefax)\.?\s*[:.]?\s*"
                     r"(\+?\(?\d[\d\s/()\-–]{5,22}\d)", re.I)


def _d(j, m, t):
    try:
        d = date(int(j), int(m), int(t))
    except ValueError:
        return None
    return d.isoformat() if 1900 <= d.year <= 2100 else None


def _jahr2(jj: str):
    """Zweistellige Jahre: 00-40 -> 20xx, 70-99 -> 19xx, dazwischen unklar (beide Möglichkeiten)."""
    j = int(jj)
    if j <= 40:
        return [2000 + j]
    if j >= 70:
        return [1900 + j]
    return [1900 + j, 2000 + j]


def _daten(text):
    """(start, ende, roh, optionen) für jedes Datum; mehr als eine Option = unklar."""
    for m in D_NUM.finditer(text):
        jahre = [int(m[3])] if len(m[3]) == 4 else _jahr2(m[3])
        opt = [x for x in (_d(j, m[2], m[1]) for j in jahre) if x]
        if opt:
            yield m.start(), m.end(), m[0], opt
    for m in D_TXT.finditer(text):
        if (x := _d(m[3], _MON[m[2].lower()], m[1])):
            yield m.start(), m.end(), m[0], [x]
    for m in D_ISO.finditer(text):
        if (x := _d(m[1], m[2], m[3])):
            yield m.start(), m.end(), m[0], [x]
    for m in D_SLASH.finditer(text):
        a, b = int(m[1]), int(m[2])
        opt = list(dict.fromkeys(x for x in (_d(m[3], b, a), _d(m[3], a, b)) if x))  # TT/MM zuerst
        if opt:
            yield m.start(), m.end(), m[0], opt


def betrag_normal(s: str):
    """'1.234,50' -> ['1234.50']; '1,500' -> ['1500.00', '1.50'] (unklar); sonst []."""
    s = s.replace("−", "-").replace("'", "").replace(" ", "").replace(" ", "").replace(" ", "")
    s = re.sub(r"[.,]--?$", "", s)
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "." in s and "," in s:
        dez = max(s.rfind("."), s.rfind(","))
        s = re.sub(r"[.,]", "", s[:dez]) + "." + s[dez + 1:]
        opt = [s]
    elif "," in s:
        vor, _, nach = s.rpartition(",")
        if s.count(",") > 1:
            opt = [s.replace(",", "")]
        elif len(nach) == 3:
            opt = [vor + nach, vor + "." + nach]  # 1,500: Tausender oder Dezimal?
        else:
            opt = [vor + "." + nach]
    elif "." in s:
        vor, _, nach = s.rpartition(".")
        opt = [s.replace(".", "")] if s.count(".") > 1 or len(nach) == 3 else [s]
    else:
        opt = [s]
    erg = []
    for o in opt:
        try:
            erg.append(f"{'-' if neg else ''}{Decimal(o).quantize(Decimal('0.01'))}")
        except InvalidOperation:
            pass
    return erg


def iban_pruefen(s: str) -> bool:
    s = s.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{8,30}", s):
        return False
    zahl = "".join(str(int(c, 36)) for c in s[4:] + s[:4])
    return int(zahl) % 97 == 1


def _iban(roh: str):
    """(normalisiert, gültig) oder None, wenn es keine IBAN sein kann (unbekanntes Land, zu kurz).
    Überzählige Zeichen am Ende (angehängtes Wort) werden abgeschnitten."""
    s = roh.replace(" ", "").upper()
    n = IBAN_LAENGE.get(s[:2])
    if not n or len(s) < n:
        return None
    s = s[:n]
    return s, iban_pruefen(s)

def _kennung_wert(rest: str) -> str:
    """Wert hinter einem Kennungs-Etikett: Token mit Ziffern (oder kurze Großbuchstaben-Teile),
    getrennt durch einzelne Leerzeichen, bis zum ersten Wort."""
    teile = []
    for tok in re.split(r"( {1,2})", rest.split("\n")[0][:60]):
        if not tok.strip():
            if len(tok) > 1 and teile:
                break
            continue
        if not _TOKEN.fullmatch(tok) or not (re.search(r"\d", tok) or len(tok) <= 4):
            break
        teile.append(tok)
    while teile and not re.search(r"\d", teile[-1]):
        teile.pop()
    wert = " ".join(teile).rstrip(".,/-")
    return wert if re.search(r"\d", wert) and len(wert) >= 3 else ""


def telefon_normal(s: str) -> str:
    s = s.replace("(0)", "")
    ziffern = re.sub(r"[^\d+]", "", s)
    if ziffern.startswith("00"):
        ziffern = "+" + ziffern[2:]
    elif ziffern.startswith("0"):
        ziffern = "+49" + ziffern[1:]
    return ziffern


ZAHLWORT = {"eines": 1, "einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "sechs": 6, "acht": 8}
# Fristbeginn = Datum des Schreibens: berechenbar
AB_SCHREIBEN = re.compile(r"(?:ab|nach|seit)\s+(?:dem\s+)?(?:Rechnungsdatum|Ausstellungsdatum|Rechnungsstellung|"
                          r"Datum\s+(?:dieses|des|der)\s+(?:Schreibens|Briefes|Rechnung|Bescheides))", re.I)
# Fristbeginn hängt von einem Ereignis ab, das im Dokument nicht steht (Zugang, Bekanntgabe …)
AB_EREIGNIS = re.compile(r"\b(?:nach|ab|seit|vom|mit)\b|Bekanntgabe|Zustellung|Zugang|Erhalt|Eingang|Widerruf", re.I)


def _monate_dazu(d: date, n: int) -> date:
    j, m = divmod(d.month - 1 + n, 12)
    j, m = d.year + j, m + 1
    for t in (d.day, 30, 29, 28):  # Monatsende: 31.01. + 1 Monat = 28./29.02. (§ 188 Abs. 3 BGB)
        try:
            return date(j, m, t)
        except ValueError:
            pass


def _frist_relativ(roh: str, dokdatum: str | None) -> dict:
    """Relative Frist: berechnet, wenn sie ab dem Datum des Schreibens läuft (Tage/Wochen/Monate);
    hängt sie an Zugang, Bekanntgabe o. Ä., ist sie nicht sicher berechenbar -> prüfen.
    Allgemeine Angaben ohne Bezugspunkt ("innerhalb von 2 Wochen melden wir uns") werden nur aufgeführt."""
    w = {"art": "frist", "roh": roh, "wert": None}
    m = re.search(r"(eines|einem|einer|zwei|drei|vier|sechs|acht|\d{1,3})\s+(Monat|Woche|Werktag|Kalendertag|Tag)",
                  roh, re.I)
    n = int(m[1]) if m[1].isdigit() else ZAHLWORT[m[1].lower()]
    einheit = m[2].lower()
    if AB_SCHREIBEN.search(roh) and dokdatum and einheit != "werktag":
        start = date.fromisoformat(dokdatum)
        if einheit == "monat":
            w["wert"] = _monate_dazu(start, n).isoformat()
        else:
            w["wert"] = date.fromordinal(start.toordinal() + n * (7 if einheit == "woche" else 1)).isoformat()
        mehrzahl = {"tag": "Tage", "kalendertag": "Kalendertage", "woche": "Wochen", "monat": "Monate"}[einheit]
        w["berechnet"] = f"Datum des Schreibens {dokdatum} + {n} {mehrzahl}"
    elif AB_EREIGNIS.search(roh) or AB_SCHREIBEN.search(roh):
        w.update(pruefen=True, grund="Frist nicht berechenbar")
    else:
        w["grund"] = "ohne Bezugspunkt"
    return w


def aus_text(text: str, dokdatum: str | None = None) -> list[dict]:
    """Alle Werte eines Textstücks, in Textreihenfolge, ohne Fundstelle.
    `dokdatum` (JJJJ-MM-TT, aus Modul 1) dient als Fristbeginn, wenn die Frist ab dem Schreiben läuft."""
    text = unicodedata.normalize("NFKC", text or "")
    werte = []  # (start, dict)
    belegt = []  # Bereiche von IBAN/Kennungen/Telefon: darin keine Beträge/Daten suchen

    def frei(a, b):
        return not any(a < y and x < b for x, y in belegt)

    for m in IBAN.finditer(text):
        if re.search(r"X{3}|\*", m[1]):
            continue
        erg = _iban(m[1])
        etikett = re.search(r"IBAN\W{0,5}$", text[max(0, m.start() - 12):m.start()], re.I)
        if not erg:
            if etikett:  # als IBAN beschriftet, aber falsche Länge
                werte.append((m.start(), {"art": "iban", "roh": m[1], "wert": None, "pruefen": True,
                                          "grund": "IBAN unvollständig"}))
                belegt.append((m.start(), m.end()))
            continue
        norm, ok = erg
        if not ok and not etikett and " " not in m[1]:
            continue  # zusammenhängende Zeichenkette mit falscher Prüfsumme: eher keine IBAN
        w = {"art": "iban", "roh": m[1], "wert": norm}
        if not ok:
            w.update(pruefen=True, grund="IBAN-Prüfsumme falsch")
        werte.append((m.start(), w))
        belegt.append((m.start(), m.end()))
    for m in KENNUNG_RE.finditer(text):
        if not frei(m.start(), m.end()):
            continue
        roh = _kennung_wert(text[m.end():])
        if roh:
            typ = next(k for k, v in m.groupdict().items() if v).replace("_", "-")
            werte.append((m.start(), {"art": "kennung", "typ": typ, "roh": roh,
                                      "wert": re.sub(r"\s+", "", roh).upper()}))
            belegt.append((m.end(), m.end() + len(roh)))
    for m in TELEFON.finditer(text):
        if not frei(m.start(2), m.end(2)):
            continue
        norm = telefon_normal(m[2])
        if 8 <= len(norm.lstrip("+")) <= 15:
            typ = "fax" if "fax" in m[1].lower() else "telefon"
            werte.append((m.start(), {"art": "telefon", "typ": typ, "roh": m[2].strip(), "wert": norm}))
            belegt.append((m.start(2), m.end(2)))
    for a, b, roh, opt in _daten(text):
        if not frei(a, b):
            continue
        art = "frist" if FRIST_VOR.search(text[max(0, a - 45):a]) else "datum"
        w = {"art": art, "roh": roh, "wert": opt[0] if len(opt) == 1 else None}
        if len(opt) > 1:
            w.update(pruefen=True, grund="Datum nicht eindeutig", optionen=opt)
        werte.append((a, w))
        belegt.append((a, b))
    for m in FRIST_REL.finditer(text):
        roh = " ".join(m[0].split())
        # nur aufführen, wenn kein festes Datum im selben Satzteil steht
        if not any(d[3] for d in _daten(m[0])):
            werte.append((m.start(), _frist_relativ(roh, dokdatum)))
    for m in BETRAG.finditer(text):
        zahl, cur = (m[2], m[1]) if m[1] else (m[3], m[4])
        a = m.start(2) if m[1] else m.start(3)
        if not frei(a, a + len(zahl)) or not re.search(r"\d", zahl):
            continue
        opt = betrag_normal(zahl)
        if not opt:
            continue
        w = {"art": "betrag", "roh": " ".join(m[0].split()), "wert": opt[0] if len(opt) == 1 else None,
             "waehrung": WAEHRUNG[cur.lower()]}
        if len(opt) > 1:
            w.update(pruefen=True, grund="Betrag nicht eindeutig", optionen=opt)
        werte.append((m.start(), w))
    werte.sort(key=lambda x: x[0])
    return [w for _, w in werte]


def stuecke(lesung: dict):
    """(quelle, seite, text) für jedes Textstück einer Lesung aus Modul 1.
    quelle = id in `sources` der .md (original, anhang-1 …), seite = 1-basiert oder None (Mailtext)."""
    if lesung.get("typ") == "mail":
        yield "original", None, lesung.get("text") or ""
        for a in lesung.get("anhaenge", []):
            for i, s in enumerate(a.get("seiten") or [], 1):
                yield f"anhang-{a['nr']}", i, s.get("text") or ""
            if a.get("mail"):
                yield f"anhang-{a['nr']}", None, a["mail"].get("text") or ""
    else:
        for i, s in enumerate(lesung.get("seiten") or [], 1):
            yield "original", i, s.get("text") or ""


def schluessel(w: dict) -> str:
    """Fester Schlüssel einer Fundstelle, an dem Korrekturen hängen (unabhängig von der Nummer)."""
    return f"{w['quelle']}:{w.get('seite') or 0}:{w['art']}:{w['roh']}"


def dokument(lesung: dict, doc_id: str, korr: dict | None = None, dokdatum: str | None = None) -> list[dict]:
    """Alle Werte eines Dokuments, nummeriert. Gleicher Wert auf derselben Seite zählt einmal.
    `korr` = {schluessel: normalwert oder "" (verworfen)} aus der Weboberfläche hat Vorrang."""
    korr = korr or {}
    erg, gesehen = [], set()
    for quelle, seite, text in stuecke(lesung):
        for w in aus_text(text, dokdatum):
            k = (w["art"], w.get("typ"), w.get("wert") or w["roh"], quelle, seite)
            if k in gesehen:
                continue
            gesehen.add(k)
            w = {**w, "quelle": quelle, "seite": seite}
            s = schluessel(w)
            if s in korr:
                if korr[s] == "":
                    continue  # verworfen
                w["wert"] = korr[s]
                w["geprueft"] = True
                for x in ("pruefen", "grund", "optionen"):
                    w.pop(x, None)
            erg.append(w)
    for i, w in enumerate(erg, 1):
        w["nr"] = i
        w["id"] = f"{doc_id[:12]}#{i}"
    return erg
