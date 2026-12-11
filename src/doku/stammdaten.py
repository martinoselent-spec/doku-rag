"""Stammdaten („Wissensmanifest“): von dir gepflegte, feststehende Angaben, z. B. du selbst, Ehefrau, Kinder,
Wohnorte, Fahrzeuge mit Kennzeichen, Verträge mit Versicherungs- oder Kundennummer.

Die Datei liegt in DOKU_HOME (Standard ~/doku/stammdaten.toml), also nicht im Repository, weil sie persönliche Daten
enthält. Sie wird im Reiter „Einstellungen“ bearbeitet oder von Hand. Je Eintrag ein Block `[[eintrag]]`:

    [[eintrag]]
    id = "simone"                 # fest, wird beim Anlegen aus dem Namen gebildet
    art = "Person"                # Person | Organisation | Ort | Fahrzeug | Vertrag
    name = "Simone Muster"
    bezug = "Ehefrau"             # frei: ich, Ehefrau, Kind, Wohnort, früherer Wohnort, Auto, Kfz-Versicherung …
    gehoert_zu = "ich"            # id eines anderen Eintrags (Ehefrau von …, Auto von …, Versicherung für …)
    organisation = ""             # bei Verträgen: Name des Vertragspartners
    schreibweisen = ["S. Muster", "simone.muster@example.de", "meine Frau"]
    kennungen = []                # Kennzeichen, Vertrags-/Kunden-/Versicherungsnummer, IBAN, FIN
    von = ""                      # optional, z. B. „2015“
    bis = ""
    notiz = ""

Wirkung:
- Modul 2: Personen und Organisationen werden fest zu einem Akteur mit dem Namen aus den Stammdaten zusammengeführt;
  zwei Einträge werden nie zusammengelegt. Orte, Fahrzeuge und Verträge werden eigene Akteure. Dokumente, in deren
  Werten eine Kennung vorkommt, werden mit dem Eintrag verknüpft; fast gleiche Kennungen kommen nach „Prüfen“.
- Modul 3a: Bezugswörter („meine Frau“, „unser Auto“) und Kennungen ordnen Beziehungen dem Eintrag zu; mit einem
  Dokument verknüpfte Fahrzeuge, Verträge und Orte stehen als bekannte Beteiligte im Prompt. Widerspricht eine
  belegte Beziehung „gehört zu“ den Stammdaten, kommt sie nach „Prüfen“.
- Graph: Einträge sind Basis-Knoten, `gehoert_zu` sind feste Linien mit dem Bezug als Beschriftung.

Die Stammdaten sind gesetzte Wahrheit: Das Programm leitet aus ihnen nur Zuordnungen ab, es erzeugt keine neuen
Beziehungen mit Beleg.
"""

import hashlib
import json
import re
import tomllib

from .aliase import _ascii, _slug

DATEI = "stammdaten.toml"
ARTEN = ["Person", "Organisation", "Ort", "Fahrzeug", "Vertrag"]
ORDNER = {"Organisation": "organisationen", "Person": "personen", "Ort": "orte", "Fahrzeug": "fahrzeuge",
          "Vertrag": "vertraege"}
SACHEN = {"Ort", "Fahrzeug", "Vertrag"}
FELDER = ["id", "art", "name", "bezug", "gehoert_zu", "organisation", "schreibweisen", "kennungen", "von", "bis",
          "notiz"]
LISTEN = {"schreibweisen", "kennungen"}

# Bezugswörter, die aus dem Bezug folgen (zusätzlich zu den eigenen Schreibweisen)
BEZUGSWOERTER = {  # „ich“ fehlt mit Absicht: in fremden Briefen ist „ich“ der Sachbearbeiter
    "ehefrau": ["meine Frau", "meine Ehefrau", "Ehefrau", "Ehegattin", "meiner Frau", "meiner Ehefrau"],
    "ehemann": ["mein Mann", "mein Ehemann", "Ehemann", "Ehegatte", "meinem Mann", "meinem Ehemann"],
    "tochter": ["meine Tochter", "unsere Tochter", "Tochter"],
    "sohn": ["mein Sohn", "unser Sohn", "Sohn"],
    "wohnort": ["unsere Wohnung", "meine Wohnung", "Wohnanschrift", "unser Haus"],
    "auto": ["mein Auto", "unser Auto", "mein Fahrzeug", "unser Fahrzeug", "mein Pkw", "unser Pkw"],
}

MIN_KENNUNG = 5      # kürzere Kennungen werden nicht im Text gesucht (zu viele Zufallstreffer)
AEHNLICH = 88        # fuzz.ratio, ab dem eine abweichende Kennung als „fast gleich“ gilt


class StammdatenFehler(ValueError):
    pass


def pfad(cfg):
    return cfg.home / DATEI


def kennung_norm(s: str) -> str:
    """'M-AB 123' -> 'MAB123'; '123 456/7' -> '1234567'."""
    return re.sub(r"[^A-Z0-9]", "", _ascii(s or "").upper())


def _eintrag(roh: dict) -> dict:
    e = {}
    for k in FELDER:
        v = roh.get(k, [] if k in LISTEN else "")
        if k in LISTEN:
            if isinstance(v, str):
                v = [x for x in v.splitlines()]
            v = [" ".join(str(x).split()) for x in v if str(x).strip()]
            v = list(dict.fromkeys(v))
        else:
            v = " ".join(str(v).split()) if k != "notiz" else str(v).strip()
        e[k] = v
    return e


def eintrag_id(e: dict) -> str:
    return _slug(" ".join(str(e.get("id") or e.get("name") or "").split())) or "eintrag"


def pruefen(eintraege: list[dict]) -> list[dict]:
    """Einträge vereinheitlichen und prüfen. Wirft StammdatenFehler mit einer lesbaren Meldung."""
    erg, ids = [], set()
    for roh in eintraege:
        e = _eintrag(roh)
        if not e["name"]:
            raise StammdatenFehler("Ein Eintrag hat keinen Namen.")
        if e["art"] not in ARTEN:
            raise StammdatenFehler(f"„{e['name']}“: Art muss eine von {', '.join(ARTEN)} sein.")
        e["id"] = eintrag_id(e)
        if e["id"] in ids:
            raise StammdatenFehler(f"Die ID „{e['id']}“ kommt doppelt vor.")
        ids.add(e["id"])
        erg.append(e)
    for e in erg:
        if e["gehoert_zu"] and e["gehoert_zu"] not in ids:
            raise StammdatenFehler(f"„{e['name']}“: gehört zu „{e['gehoert_zu']}“, diesen Eintrag gibt es nicht.")
        if e["gehoert_zu"] == e["id"]:
            raise StammdatenFehler(f"„{e['name']}“ kann nicht zu sich selbst gehören.")
    return erg


def laden(cfg) -> list[dict]:
    p = pfad(cfg)
    if not p.exists():
        return []
    try:
        daten = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise StammdatenFehler(f"{DATEI} ist kein gültiges TOML: {e}") from e
    return pruefen(daten.get("eintrag", []))


def _toml_wert(v) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(_toml_wert(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)  # JSON-Strings sind gültige TOML-Basisstrings


def text(eintraege: list[dict]) -> str:
    zeilen = ["# Stammdaten (Wissensmanifest) für doku-rag. Persönliche Daten: gehört nicht ins Git.",
              "# Bearbeiten im Reiter „Einstellungen“ oder hier von Hand (Aufbau: siehe src/doku/stammdaten.py).", ""]
    for e in eintraege:
        zeilen.append("[[eintrag]]")
        for k in FELDER:
            v = e.get(k)
            if v or k in ("id", "art", "name"):
                zeilen.append(f"{k} = {_toml_wert(v)}")
        zeilen.append("")
    return "\n".join(zeilen)


def speichern(cfg, eintraege: list[dict]) -> list[dict]:
    eintraege = pruefen(eintraege)
    p = pfad(cfg)
    neu = text(eintraege)
    tomllib.loads(neu)  # Selbstkontrolle
    tmp = p.with_name(p.name + ".part")
    tmp.write_text(neu, encoding="utf-8")
    tmp.replace(p)
    return eintraege


def stand(eintraege: list[dict]) -> str:
    return hashlib.sha256(json.dumps(eintraege, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


# ---------- abgeleitete Angaben ----------

def akteur_id(e: dict) -> str:
    return f"{ORDNER[e['art']]}/{e['id']}"


def bezugswoerter(e: dict) -> list[str]:
    b = _ascii(e["bezug"]).strip()
    for k, woerter in BEZUGSWOERTER.items():
        if b == k or b.startswith(k + " ") or (k == "auto" and b in ("pkw", "fahrzeug", "kfz")):
            return woerter
    return []


def namen(e: dict) -> list[str]:
    """Alle Namen, unter denen der Eintrag im Text oder in einer Beziehung vorkommen kann."""
    return list(dict.fromkeys([e["name"], *e["schreibweisen"], *bezugswoerter(e)]))


def kennungen(e: dict) -> list[str]:
    return [k for k in (kennung_norm(x) for x in e["kennungen"]) if len(k) >= MIN_KENNUNG]


def beschreibung(e: dict, alle: dict) -> str:
    """Kurzer Text für den Prompt, z. B. „VW Golf (Fahrzeug, Auto von Max Muster, M-AB 123)“."""
    teile = [e["art"]]
    if e["bezug"]:
        zu = alle.get(e["gehoert_zu"])
        teile.append(e["bezug"] + (f" von {zu['name']}" if zu else ""))
    if e["organisation"]:
        teile.append(f"bei {e['organisation']}")
    teile += e["kennungen"]
    return f"{e['name']} ({', '.join(teile)})"
