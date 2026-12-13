"""Modul 3a: Chunks. Teilen an natürlichen Grenzen (Seite, Absatz, Tabelle, Mailzitat, Anhang), dann auf
ca. 400–600 Tokens packen. Kein LLM. Übernommen und verschlankt aus dem alten `chunks.py` (Dokumentenwissen).

Ein Chunk überschreitet nie die Grenze einer Quelle (Mailtext, Anhang 1, Anhang 2 …) und nie die Grenze
zwischen eigenem Mailtext und Zitat. Seitenwechsel sind bevorzugte Schnittstellen.
"""

import re
import unicodedata
from dataclasses import dataclass

ZITAT_TRENNER = re.compile(
    r"^\s*[-–_ ]*\s*(Ursprüngliche Nachricht|Original Message|Weitergeleitete Nachricht|Forwarded message|"
    r"Originalnachricht|Nachricht weitergeleitet)\s*[-–_ ]*\s*$", re.I | re.M)
ZITAT_AM_SCHRIEB = re.compile(r"^(Am|On) .{4,120}(schrieb|wrote|a écrit)[^\n]{0,80}:\s*$", re.M)
KOPF_VON = re.compile(r"^\s*\*?(Von|From)\s*:\*?\s+\S", re.I)
KOPF_FOLGE = re.compile(r"^\s*\*?(Gesendet|Datum|Date|Sent|An|To|Betreff|Subject|Cc)\s*:", re.I)
ZAHL = re.compile(r"\d[\d.,]*")

# Textbausteine in Mails (Vertraulichkeitshinweise, Druck-/Virenhinweise, „Gesendet von …“). Sie tragen keinen
# Inhalt, sind oft englisch und würden sonst als Textstelle eines Treffers erscheinen.
BAUSTEIN = re.compile((
    r"\b(?:is|are) confidential\b|intended (?:solely|only) for|not the intended recipient|"
    r"received this (?:e-?mail|message|communication) in error|confidentiality notice|"
    r"toute reproduction|think before you print|save paper|"
    r"vertrauliche (?:und/oder rechtlich geschützte )?informationen|nicht der (?:richtige|beabsichtigte) (?:adressat|empfänger)|"
    r"(?:e-?mail|nachricht|information in dieser e-?mail) ist vertraulich|irrtümlich erhalten|irrtümlichen erhalt|"
    r"fälschlicherweise erhalten|privilegierte/vertrauliche|ausschließlich für den (?:adressaten|empfänger)|nur für die genannten empfänger|"
    r"unbefugte (?:weitergabe|nutzung|kopie)|virenbefallener|unverschlüsselte mails und attachments|"
    r"denken sie an die umwelt|bevor sie diese (?:e-?mail|nachricht) ausdrucken|"
    r"^\s*(?:gesendet von|sent from) (?:outlook|meinem|my|mail|yahoo|gmx|web\.de)").replace(" ", r"\s+"), re.I | re.M)


@dataclass
class Block:
    text: str
    quelle: str         # original | anhang-1 …
    seite: int | None   # 1-basiert, None = Mailtext
    art: str = "text"   # text | zitat | tabelle
    teil: int = 0       # Schnittgrenze: je Quelle und Zitatteil verschieden


def zitat_starts(text: str) -> list[int]:
    """Zeichenpositionen, an denen ein zitierter oder weitergeleiteter Mailteil beginnt."""
    starts = {m.start() for m in ZITAT_TRENNER.finditer(text)} | {m.start() for m in ZITAT_AM_SCHRIEB.finditer(text)}
    zeilen = text.splitlines(keepends=True)
    pos = 0
    for i, z in enumerate(zeilen):
        if KOPF_VON.match(z) and sum(bool(KOPF_FOLGE.match(f)) for f in zeilen[i + 1:i + 5]) >= 2:
            starts.add(pos)
        pos += len(z)
    for m in re.finditer(r"(?:^>.*\n?){2,}", text, re.M):
        starts.add(m.start())
    erg = []
    for s in sorted(starts):
        if not erg or len(text[erg[-1]:s].strip().splitlines()) > 1:
            erg.append(s)
    return [s for s in erg if text[:s].strip()]


def _tabellenzeile(z: str) -> bool:
    z = z.strip()
    if not z or len(z) > 200:
        return False
    return len(ZAHL.findall(z)) >= 2 and len(z.split()) <= 14 or len(re.split(r"\s{3,}|\t", z)) >= 3


BAUSTEIN_TITEL = re.compile(r"(?:Datenschutzhinweis|Hinweis|Rechtlicher Hinweis|Confidentiality|Disclaimer|"
                            r"Vertraulichkeit)e?\s*:?\s*$", re.I)
BAUSTEIN_ENDE = re.compile(r"[-–_ ]*(?:Ursprüngliche Nachricht|Original Message|Weitergeleitete Nachricht)|"
                           r"\b(?:Von|From)\s*:|\bSehr geehrte|\bHallo\b|\n\s*\n")


def bausteine_entfernen(text: str) -> str:
    """Schneidet Textbausteine aus: vom Satzanfang des Treffers bis zum nächsten Mailkopf, zur nächsten Anrede
    oder zum Absatzende. Inhalt davor und danach bleibt."""
    pos = 0
    while m := BAUSTEIN.search(text, pos):
        vor = text[:m.start()]
        start = max(vor.rfind(". "), vor.rfind("\n"), vor.rfind("*** ")) + 1
        if t := BAUSTEIN_TITEL.search(text[:start].rstrip()):
            start = t.start()
        ende = BAUSTEIN_ENDE.search(text, m.end())
        ende = ende.start() if ende else len(text)
        text = text[:start].rstrip() + ("\n" if start and ende < len(text) else "") + text[ende:].lstrip(" ")
        pos = start
    return text.strip()


def ohne_bausteine(text: str) -> str:
    """Text ohne Textbausteine, absatzweise (für die Textstelle eines Treffers)."""
    return "\n\n".join(t for a in re.split(r"\n\s*\n", text) if (t := bausteine_entfernen(a)))


def absaetze(text: str, quelle: str, seite, art: str = "text", teil: int = 0) -> list[Block]:
    """Teilt an Leerzeilen; zusammenhängende Tabellenzeilen werden ein eigener Block."""
    bloecke = []
    for m in re.finditer(r"\S(?:.*?\S)?(?=\n\s*\n|\s*$)", text, re.S):
        roh = bausteine_entfernen(m.group(0))
        if not roh:
            continue
        zeilen = roh.splitlines()
        tabelle = len(zeilen) >= 3 and sum(map(_tabellenzeile, zeilen)) >= 0.6 * len(zeilen)
        bloecke.append(Block(roh, quelle, seite, "tabelle" if tabelle and art == "text" else art, teil))
    return bloecke


def bloecke(stuecke) -> list[Block]:
    """Blöcke aus den Textstücken einer Lesung: [(quelle, seite, text)] wie `werte.stuecke`."""
    erg, teil, letzte_quelle = [], 0, None
    for quelle, seite, text in stuecke:
        if not text.strip():
            continue
        if quelle != letzte_quelle:
            teil += 1
            letzte_quelle = quelle
        if seite is None:  # Mailtext: eigener Text und Zitate getrennt
            grenzen = [0] + zitat_starts(text) + [len(text)]
            for i, (a, b) in enumerate(zip(grenzen, grenzen[1:])):
                if i:
                    teil += 1
                erg += absaetze(text[a:b], quelle, None, "zitat" if i else "text", teil)
        else:
            erg += absaetze(text, quelle, seite, "text", teil)
    return erg


class Packer:
    def __init__(self, ziel=450, max_=600, min_=120, zeichen_je_token=3.5):
        self.ziel, self.max, self.min, self.zjt = ziel, max_, min_, zeichen_je_token

    def tokens(self, text: str) -> int:
        return max(1, round(len(text) / self.zjt))

    def _teilen(self, b: Block) -> list[Block]:
        """Zu großer Block: an Satzenden, sonst an Zeilen bzw. Leerzeichen teilen."""
        if self.tokens(b.text) <= self.max:
            return [b]
        max_z = int(self.max * self.zjt)
        teile, start, t = [], 0, b.text
        while len(t) - start > max_z:
            fenster = t[start:start + max_z]
            schnitt = max(fenster.rfind(". "), fenster.rfind(".\n"), fenster.rfind("! "), fenster.rfind("? "))
            if schnitt < max_z * 0.5:
                schnitt = fenster.rfind("\n")
            if schnitt < max_z * 0.5:
                schnitt = fenster.rfind(" ")
            if schnitt <= 0:
                schnitt = max_z - 1
            teile.append(t[start:start + schnitt + 1])
            start += schnitt + 1
        teile.append(t[start:])
        return [Block(x.strip(), b.quelle, b.seite, b.art, b.teil) for x in teile if x.strip()]

    def packen(self, bloecke: list[Block]) -> list[list[Block]]:
        gruppen, akt, n = [], [], 0
        for b in [t for b in bloecke for t in self._teilen(b)]:
            tb = self.tokens(b.text)
            wechsel = akt and b.teil != akt[-1].teil
            seitenwechsel = akt and b.seite != akt[-1].seite
            if akt and (wechsel or n + tb > self.max or (n + tb > self.ziel and n >= self.min)
                        or (seitenwechsel and n >= self.ziel * 0.6)):
                gruppen.append(akt)
                akt, n = [], 0
            akt.append(b)
            n += tb
        if akt:
            # zu kleiner Rest an die vorige Gruppe hängen, wenn das passt
            if gruppen and n < self.min and gruppen[-1][-1].teil == akt[0].teil \
                    and sum(self.tokens(x.text) for x in gruppen[-1]) + n <= self.max:
                gruppen[-1] += akt
            else:
                gruppen.append(akt)
        return gruppen


def normalisieren(text: str) -> str:
    """NFKC: Ligaturen und Kompatibilitätszeichen zu normalen Buchstaben (für Volltext und Embedding)."""
    return unicodedata.normalize("NFKC", text)


def chunks(stuecke, packer: Packer) -> list[dict]:
    """Chunks eines Dokuments: [{quelle, seite_von, seite_bis, art, text}]."""
    erg = []
    for g in packer.packen(bloecke(stuecke)):
        arten = {b.art for b in g}
        seiten = [b.seite for b in g if b.seite]
        erg.append({"quelle": g[0].quelle, "seite_von": min(seiten) if seiten else None,
                    "seite_bis": max(seiten) if seiten else None,
                    "art": arten.pop() if len(arten) == 1 else "text",
                    "text": normalisieren("\n\n".join(b.text.strip() for b in g))})
    return erg
