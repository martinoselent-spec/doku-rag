"""Graph-Ansicht der Beziehungen (Modul 3a): Knoten sind Akteure aus Modul 2 und, wo das Objekt kein Akteur ist,
der Text des Objekts (Vertrag, Frist, Forderung …). Kanten fassen gleiche Beziehungen zwischen zwei Knoten zusammen
und tragen die Belege mit Dokument. Nur belegte und bestätigte Beziehungen; keine eigene Graph-Datenbank, alles aus
doku.sqlite. Einträge aus den Stammdaten sind Basis-Knoten; ihr „gehört zu“ ist eine feste Linie (Relation „stamm“,
beschriftet mit dem Bezug, ohne Beleg)."""

import json
import re

STATUS = ("belegt", "bestaetigt")
MAX_BELEGE = 20  # je Kante mitgeschickte Belege


def _textknoten(text: str) -> str:
    return "t:" + re.sub(r"\s+", " ", (text or "").strip().lower())[:120]


def filterwerte(con) -> dict:
    """Auswahllisten: Akteure mit Anzahl Beziehungen, Themen, Jahre, Relationen."""
    akteure = [dict(r) for r in con.execute(
        "SELECT a.id, a.name, a.art, count(b.id) n FROM akteure a LEFT JOIN beziehungen b "
        "ON a.id IN (b.subjekt_akteur, b.objekt_akteur) AND b.status IN (?,?) GROUP BY a.id "
        "HAVING n > 0 OR a.stamm IS NOT NULL ORDER BY a.name", STATUS)]
    themen, jahre = set(), set()
    for (felder,) in con.execute("SELECT DISTINCT d.felder FROM dokumente d JOIN beziehungen b ON b.dok=d.id "
                                 "WHERE b.status IN (?,?)", STATUS):
        f = json.loads(felder or "{}")
        themen.add(f.get("thema") or "Unsortiert")
        if f.get("jahr"):
            jahre.add(str(f["jahr"]))
    relationen = [r[0] for r in con.execute("SELECT DISTINCT relation FROM beziehungen WHERE status IN (?,?) "
                                            "ORDER BY relation", STATUS)]
    return {"akteure": akteure, "themen": sorted(themen), "jahre": sorted(jahre, reverse=True),
            "relationen": relationen}


def daten(con, akteur: str = "", thema: str = "", jahr: str = "", relation: str = "", sachen: bool | None = None,
          max_kanten: int = 400, stamm: bool = True) -> dict:
    """Knoten und Kanten für vis-network. `sachen`: auch Objekte, die kein Akteur sind (Standard: nur mit Akteur).
    `stamm`: feste Linien aus den Stammdaten zeigen."""
    if sachen is None:
        sachen = bool(akteur)
    namen, basis = {}, {}
    for r in con.execute("SELECT id, name, art, stamm FROM akteure"):
        namen[r["id"]] = (r["name"], r["art"])
        if r["stamm"]:
            basis[r["id"]] = json.loads(r["stamm"])
    sql = ("SELECT b.dok, b.subjekt, b.subjekt_akteur, b.relation, b.objekt, b.objekt_akteur, b.beleg, b.seite, "
           "d.felder FROM beziehungen b JOIN dokumente d ON d.id=b.dok WHERE b.status IN (?,?)")
    args: list = list(STATUS)
    if akteur:
        sql += " AND ? IN (b.subjekt_akteur, b.objekt_akteur)"
        args.append(akteur)
    if relation:
        sql += " AND b.relation=?"
        args.append(relation)
    kanten: dict[tuple, dict] = {}
    knoten: dict[str, dict] = {}

    def knoten_fuer(akt, text):
        if akt and akt in namen:
            k = "a:" + akt
            knoten.setdefault(k, {"id": k, "label": namen[akt][0], "art": namen[akt][1], "akteur": akt, "n": 0,
                                  "stamm": basis[akt]["beschreibung"] if akt in basis else None})
        elif sachen and text:
            k = _textknoten(text)
            knoten.setdefault(k, {"id": k, "label": text.strip()[:60], "art": "Sache", "n": 0})
        else:
            return None
        return k

    for r in con.execute(sql, args):
        f = json.loads(r["felder"] or "{}")
        if thema and (f.get("thema") or "Unsortiert") != thema:
            continue
        if jahr and str(f.get("jahr") or "") != jahr:
            continue
        s = knoten_fuer(r["subjekt_akteur"], r["subjekt"])
        o = knoten_fuer(r["objekt_akteur"], r["objekt"])
        if not s or not o or s == o:
            continue
        k = kanten.setdefault((s, o, r["relation"]), {"from": s, "to": o, "relation": r["relation"], "n": 0,
                                                      "belege": []})
        k["n"] += 1
        if len(k["belege"]) < MAX_BELEGE:
            k["belege"].append({"dok": r["dok"], "beleg": r["beleg"], "seite": r["seite"], "datum": f.get("datum"),
                                "betreff": f.get("betreff") or f.get("beschreibung") or ""})
    liste = sorted(kanten.values(), key=lambda k: -k["n"])
    gekuerzt = max(0, len(liste) - max_kanten)
    liste = liste[:max_kanten]
    if stamm and relation in ("", "stamm") and not thema and not jahr:
        for aid, st in sorted(basis.items()):
            zu = st.get("gehoert_zu")
            if zu not in namen or (akteur and akteur not in (aid, zu)):
                continue
            s, o = knoten_fuer(aid, None), knoten_fuer(zu, None)
            liste.append({"from": s, "to": o, "relation": "stamm", "bezug": st.get("bezug") or "gehört zu",
                          "n": 0, "belege": []})
    benutzt = {k["from"] for k in liste} | {k["to"] for k in liste}
    for k in liste:
        knoten[k["from"]]["n"] += k["n"]
        knoten[k["to"]]["n"] += k["n"]
    if stamm and not relation and not thema and not jahr:  # Basis-Knoten auch ohne Linie zeigen
        for aid in basis:
            if not akteur or akteur == aid:
                benutzt.add(knoten_fuer(aid, None))
    return {"knoten": [knoten[k] for k in knoten if k in benutzt], "kanten": liste, "gekuerzt": gekuerzt,
            "beziehungen": sum(k["n"] for k in liste)}
