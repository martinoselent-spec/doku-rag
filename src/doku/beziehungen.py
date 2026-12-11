"""Modul 3a: Beziehungen mit wörtlichem Beleg. Ein LLM liest das Dokument und liefert Beziehungen als JSON;
das Programm prüft jeden Beleg gegen den Originaltext und bestimmt daraus Quelle und Seite.

Nur Beziehungen, deren Beleg wörtlich im Text steht, gelten als belegt. Alles andere geht nach „Prüfen“.
Personen und Organisationen werden auf die Akteure aus Modul 2 abgebildet, damit keine neuen Dubletten entstehen.
Prompt und Schema folgen dem Modelltest vom 06.12.2026 (qwen3:4b-instruct-2507), beschränkt auf Beziehungen.
"""

import re
import unicodedata

from .aliase import schluessel
from .stammdaten import MIN_KENNUNG, kennung_norm

PROMPT_VERSION = 1
RELATIONEN = ["sendet_an", "betrifft_vertrag", "fordert_zahlung", "erstattet", "setzt_frist", "antwortet_auf",
              "verweist_auf", "gehoert_zu", "kuendigt", "bestaetigt"]
RELATION_TEXT = {"sendet_an": "sendet an", "betrifft_vertrag": "betrifft Vertrag", "fordert_zahlung": "fordert Zahlung",
                 "erstattet": "erstattet", "setzt_frist": "setzt Frist", "antwortet_auf": "antwortet auf",
                 "verweist_auf": "verweist auf", "gehoert_zu": "gehört zu", "kuendigt": "kündigt",
                 "bestaetigt": "bestätigt"}

S = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {"beziehungen": {"type": "array", "items": {
        "type": "object",
        "properties": {"subjekt": S, "relation": {"type": "string", "enum": RELATIONEN}, "objekt": S, "beleg": S},
        "required": ["subjekt", "relation", "objekt", "beleg"]}}},
    "required": ["beziehungen"],
}

PROMPT = """Finde in dem folgenden Dokument die Beziehungen zwischen Beteiligten, Verträgen, Forderungen und Fristen und gib sie als JSON gemäß Schema aus.
Regeln:
- relation nur aus den erlaubten Werten: {relationen}.
- subjekt und objekt: wer oder was (Organisation, Person, Vertrag mit Nummer, Betrag, Datum). Bekannte Beteiligte dieses Dokuments, bitte genau so schreiben: {akteure}.
- beleg ist ein wörtliches kurzes Zitat (max. 20 Wörter) aus dem Text, das die Beziehung zeigt. Zeichen für Zeichen abschreiben, nichts umformulieren, nichts auslassen.
- Nur was ausdrücklich im Text steht. Erfinde nichts. Gibt es keine Beziehung, ist die Liste leer.

Dokument:
\"\"\"
{text}
\"\"\""""


def eingabetext(stuecke, kopf: str, max_zeichen: int) -> tuple[str, bool]:
    """Text für das LLM: Kopfzeile, dann die Stücke mit Seitenmarken. (text, gekürzt)."""
    teile = [kopf] if kopf else []
    for quelle, seite, text in stuecke:
        if not text.strip():
            continue
        marke = ("" if quelle == "original" else f"Anhang {quelle.removeprefix('anhang-')}") + \
            (f"{', ' if quelle != 'original' else ''}Seite {seite}" if seite else "")
        teile.append((f"[{marke}]\n" if marke else "") + text.strip())
    voll = "\n\n".join(teile)
    return voll[:max_zeichen], len(voll) > max_zeichen


def prompt(text: str, akteure: list[str]) -> str:
    return PROMPT.format(relationen=", ".join(RELATIONEN), akteure="; ".join(akteure) or "(keine bekannt)",
                         text=text)


# ---------- Beleg prüfen ----------

_ERSATZ = str.maketrans({"„": '"', "“": '"', "”": '"', "‚": "'", "‘": "'", "’": "'", "«": '"', "»": '"',
                         "–": "-", "—": "-", "­": None, " ": " "})


def norm(s: str) -> str:
    """Für den Belegvergleich: NFKC, Anführungszeichen/Striche vereinheitlicht, Silbentrennung am Zeilenende
    entfernt, Leerraum zusammengefasst, klein geschrieben. Wörter und Zeichen bleiben sonst unverändert."""
    s = unicodedata.normalize("NFKC", s).translate(_ERSATZ)
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)
    s = re.sub(r"[*_`#|>]+", " ", s)  # Markdown-Zeichen aus Modul 1
    return re.sub(r"\s+", " ", s).strip().lower()


def beleg_finden(beleg: str, stuecke) -> tuple[str, int | None] | None:
    """(quelle, seite) des ersten Stücks, in dem der Beleg wörtlich steht, sonst None.
    Ein Beleg mit Auslassung („…“) zählt, wenn alle Teile in derselben Reihenfolge im selben Stück stehen."""
    teile = [norm(t).strip(" .,;:") for t in re.split(r"\.\.\.|…|\[\.\.\.\]", beleg)]
    teile = [t for t in teile if t]
    if not teile or sum(len(t.split()) for t in teile) < 2:
        return None
    for quelle, seite, text in stuecke:
        n = norm(text)
        pos = 0
        for t in teile:
            i = n.find(t, pos)
            if i < 0:
                break
            pos = i + len(t)
        else:
            return quelle, seite
    return None


# ---------- Akteure ----------

def akteur_index(akteure: dict) -> dict:
    """{schluessel: akteur_id} über alle Schreibweisen aller Akteure aus Modul 2. Stammdaten gehen vor: ihre Namen,
    Bezugswörter („meine Frau“) und Kennungen (unter dem Schlüssel „§kennungen“) werden zuerst eingetragen."""
    idx, kenn = {}, []
    reihe = sorted(akteure.items(), key=lambda x: not x[1].get("stamm"))
    for aid, a in reihe:
        person = a["art"] == "Person"
        st = a.get("stamm") or {}
        for name in [a["name"], *a.get("aliase", []), *st.get("woerter", [])]:
            for k in {schluessel(name, person), schluessel(name)}:
                if k:
                    idx.setdefault(k, aid)
        kenn += [(k, aid) for k in st.get("kennungen", [])]
    if kenn:
        idx["§kennungen"] = sorted(kenn, key=lambda x: -len(x[0]))
    return idx


def akteur_von(name: str, idx: dict) -> str | None:
    """Akteur zu einem Namen aus einer Beziehung: gleiche Schreibweise, sonst eine Kennung aus den Stammdaten, die
    im Namen vorkommt („Vertrag Nr. 123 456“, „Pkw M-AB 123“)."""
    if not name:
        return None
    aid = idx.get(schluessel(name)) or idx.get(schluessel(name, True))
    if aid or "§kennungen" not in idx:
        return aid
    n = kennung_norm(name)
    if len(n) >= MIN_KENNUNG:
        for k, aid in idx["§kennungen"]:
            if k in n:
                return aid
    return None


KONFLIKT = "widerspricht den Stammdaten"


def stamm_konflikt(b: dict, akteure: dict) -> bool:
    """„X gehört zu Person P“, obwohl X laut Stammdaten zu einer anderen Person gehört."""
    if b["relation"] != "gehoert_zu":
        return False
    st = (akteure.get(b.get("subjekt_akteur")) or {}).get("stamm") or {}
    soll, ist = st.get("gehoert_zu"), b.get("objekt_akteur")
    return bool(soll and ist and ist != soll and (akteure.get(soll) or {}).get("art") == "Person"
                and (akteure.get(ist) or {}).get("art") == "Person")


def auswerten(antwort: dict, stuecke, idx: dict) -> list[dict]:
    """LLM-Antwort → geprüfte Beziehungen. Gleiche Beziehungen zählen einmal."""
    erg, gesehen = [], set()
    for b in antwort.get("beziehungen") or []:
        if not isinstance(b, dict):
            continue
        sub, rel, obj, beleg = (str(b.get(k) or "").strip() for k in ("subjekt", "relation", "objekt", "beleg"))
        if not (sub and obj and rel in RELATIONEN):
            continue
        k = (norm(sub), rel, norm(obj), norm(beleg))
        if k in gesehen:
            continue
        gesehen.add(k)
        fund = beleg_finden(beleg, stuecke) if beleg else None
        x = {"subjekt": sub, "relation": rel, "objekt": obj, "beleg": beleg,
             "subjekt_akteur": akteur_von(sub, idx), "objekt_akteur": akteur_von(obj, idx)}
        if fund:
            x.update(quelle=fund[0], seite=fund[1], status="belegt")
        else:
            x.update(quelle=None, seite=None, status="pruefen",
                     grund="Beleg fehlt" if not beleg else "Beleg nicht wörtlich im Text")
        erg.append(x)
    return erg
