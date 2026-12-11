"""Modul 2: Normalisierung und Aliase. Liest nur Ergebnisse von Modul 1 (doku.sqlite, arbeit/lesung/,
Ablage/) und schreibt seine eigenen dazu:

- je Dokument die Werte in Tabelle `dok_werte` und in der .md (`x-doku-werte`, `x-doku-akteure`, `# Werte`),
- je Person/Organisation eine OKF-Seite unter `Ablage/akteure/` mit `x-doku-aliase`,
- Unsicheres nach „Prüfen“ (unklare Werte je Dokument, Alias-Vorschläge im Reiter „Aliase“).

Idempotent: Werte werden nur neu gerechnet, wenn sich Lesung, Dokumentdatum, Korrekturen oder
WERTE_VERSION ändern; Dateien werden nur geschrieben, wenn sich ihr Inhalt ändert.
"""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote

import yaml

from rapidfuzz import fuzz

from . import aliase, db, stammdaten, werte
from .schreiben import _bestehend, atomar, rel_link

WERTE_VERSION = 1
AKTEURE = "akteure"

SCHEMA = """
CREATE TABLE IF NOT EXISTS dok_werte (
    id       TEXT PRIMARY KEY,   -- Dokument-ID
    eingabe  TEXT,               -- Hash aus Lesung, Datum, Korrekturen, WERTE_VERSION
    werte    TEXT,               -- JSON-Liste
    pruefen  INTEGER,            -- Anzahl unklarer Werte
    md_stand TEXT                -- Stand der .md nach dem letzten Ergänzen (Änderungszeit, Größe, Inhalt)
);
CREATE TABLE IF NOT EXISTS werte_korrekturen (
    id TEXT, schluessel TEXT, wert TEXT, zeit TEXT,   -- wert "" = verworfen
    PRIMARY KEY (id, schluessel)
);
CREATE TABLE IF NOT EXISTS akteure (
    id TEXT PRIMARY KEY, art TEXT, name TEXT, aliase TEXT, domains TEXT, schluessel TEXT,
    stamm TEXT                   -- JSON, nur für Einträge aus den Stammdaten
);
CREATE TABLE IF NOT EXISTS dok_akteure (
    dok TEXT, rolle TEXT, akteur TEXT, PRIMARY KEY (dok, rolle, akteur)
);
CREATE TABLE IF NOT EXISTS alias_vorschlaege (
    a TEXT, b TEXT, grund TEXT, punkte INTEGER, PRIMARY KEY (a, b)
);
CREATE TABLE IF NOT EXISTS alias_entscheidungen (
    a TEXT, b TEXT, entscheidung TEXT, zeit TEXT,      -- zusammen | getrennt | allein (b = '')
    PRIMARY KEY (a, b)
);
"""

WERTE_VERSION_STAMM = 1  # zusammen mit den Kennungen aus den Stammdaten Teil der Eingabe von dok_werte
ROLLE = {"absender": "Absender", "empfaenger": "Empfänger", "betrifft": "über Kennung"}
ART_NAME = {"datum": "Datum", "frist": "Frist", "betrag": "Betrag", "iban": "IBAN", "kennung": "Kennung",
            "telefon": "Telefon"}


def verbinden(pfad):
    con = db.verbinden(pfad)
    con.executescript(SCHEMA)
    if "md_stand" not in {r[1] for r in con.execute("PRAGMA table_info(dok_werte)")}:
        con.execute("ALTER TABLE dok_werte ADD COLUMN md_stand TEXT")
    if "stamm" not in {r[1] for r in con.execute("PRAGMA table_info(akteure)")}:
        con.execute("ALTER TABLE akteure ADD COLUMN stamm TEXT")
    return con


def _md_stand(pfad: Path, inhalt) -> str:
    st = pfad.stat()
    h = hashlib.sha256(json.dumps(inhalt, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    return f"{st.st_mtime_ns}:{st.st_size}:{h}"


def _dokumente(con):
    sql = "SELECT id FROM dokumente WHERE md_pfad IS NOT NULL AND status IN ('fertig','pruefen')"
    return [db.dok(con, r["id"]) for r in con.execute(sql)]


# ---------- Werte ----------

def werte_korrekturen(con, doc_id) -> dict:
    return {r["schluessel"]: r["wert"] for r in con.execute(
        "SELECT schluessel, wert FROM werte_korrekturen WHERE id=?", (doc_id,))}


def wert_korrigieren(con, doc_id, schl, wert):
    """wert=None löscht die Korrektur, "" verwirft den Wert."""
    if wert is None:
        con.execute("DELETE FROM werte_korrekturen WHERE id=? AND schluessel=?", (doc_id, schl))
    else:
        con.execute("INSERT OR REPLACE INTO werte_korrekturen VALUES (?,?,?,?)", (doc_id, schl, wert, db.jetzt()))
    con.commit()


def stamm_kennungen(stamm) -> dict:
    """{normalisierte Kennung: (eintrag_id, Kennung wie in den Stammdaten)}"""
    erg = {}
    for e in stamm:
        for roh in e["kennungen"]:
            n = stammdaten.kennung_norm(roh)
            if len(n) >= stammdaten.MIN_KENNUNG:
                erg.setdefault(n, (e["id"], roh))
    return erg


def stamm_abgleichen(ws, kenn: dict):
    """Kennungen und IBAN mit den Stammdaten vergleichen: gleich -> `stamm` = Eintrag; fast gleich (Lesefehler
    oder anderer Vertrag) -> „Prüfen“. Von dir geprüfte Werte bleiben, wie sie sind."""
    if not kenn:
        return
    for w in ws:
        if w["art"] not in ("kennung", "iban") or not w.get("wert"):
            continue
        n = stammdaten.kennung_norm(w["wert"])
        if n in kenn:
            w["stamm"] = kenn[n][0]
        elif not w.get("pruefen") and not w.get("geprueft") and len(n) >= stammdaten.MIN_KENNUNG:
            for k, (_, roh) in kenn.items():
                if abs(len(k) - len(n)) <= 1 and fuzz.ratio(k, n) >= stammdaten.AEHNLICH:
                    w["pruefen"] = True
                    w["grund"] = "weicht von den Stammdaten ab"
                    w["optionen"] = [roh]
                    break


def werte_rechnen(cfg, con, d, kenn: dict | None = None) -> tuple[list, bool]:
    """(werte, neu_gerechnet) für ein Dokument, mit Cache in dok_werte."""
    cache = cfg.arbeit / "lesung" / f"{d['id']}.json"
    if not cache.exists():
        return [], False
    korr = werte_korrekturen(con, d["id"])
    datum = d["felder"].get("datum")
    h = hashlib.sha256(cache.read_bytes())
    h.update(json.dumps([WERTE_VERSION, datum, sorted(korr.items())]).encode())
    if kenn:  # ohne Stammdaten bleibt die Eingabe wie bisher
        h.update(json.dumps([WERTE_VERSION_STAMM, sorted(kenn.items())], ensure_ascii=False).encode())
    eingabe = h.hexdigest()
    alt = con.execute("SELECT eingabe, werte FROM dok_werte WHERE id=?", (d["id"],)).fetchone()
    if alt and alt["eingabe"] == eingabe:
        return json.loads(alt["werte"]), False
    lesung = json.loads(cache.read_text(encoding="utf-8"))
    ws = werte.dokument(lesung, d["id"], korr, datum)
    stamm_abgleichen(ws, kenn or {})
    con.execute("INSERT OR REPLACE INTO dok_werte VALUES (?,?,?,?,NULL)",
                (d["id"], eingabe, json.dumps(ws, ensure_ascii=False), sum(bool(w.get("pruefen")) for w in ws)))
    return ws, True


def dok_werte(con, doc_id) -> list:
    r = con.execute("SELECT werte FROM dok_werte WHERE id=?", (doc_id,)).fetchone()
    return json.loads(r["werte"]) if r else []


# ---------- Aliase ----------

def entscheiden(con, a, b, entscheidung):
    """entscheidung: zusammen | getrennt | allein (nur a) | None (Entscheidung zurücknehmen)."""
    a, b = (a, b) if entscheidung == "allein" or not b or a <= b else (b, a)
    con.execute("DELETE FROM alias_entscheidungen WHERE a=? AND b=?", (a, b or ""))
    if entscheidung:
        con.execute("INSERT INTO alias_entscheidungen VALUES (?,?,?,?)", (a, b or "", entscheidung, db.jetzt()))
    entscheidungen_bereinigen(con)
    con.commit()


def entscheidungen_bereinigen(con) -> int:
    """Widersprüche zwischen „allein“ (abtrennen) und „zusammen“ auflösen: die jüngere Entscheidung gilt.

    Ist „allein“ jünger, verbindet ein älteres „zusammen“ die abgetrennte Schreibweise nicht mehr. Damit der Rest
    der Gruppe zusammenbleibt, wird so ein Paar (k, x) auf eine andere Schreibweise der bisherigen Gruppe von k
    umgehängt. Ist „zusammen“ jünger, fällt „allein“ weg. Gibt die Zahl geänderter Einträge zurück."""
    allein = {r["a"]: r["zeit"] for r in con.execute(
        "SELECT a, zeit FROM alias_entscheidungen WHERE entscheidung='allein'")}
    if not allein:
        return 0
    gruppe = {}
    for r in con.execute("SELECT schluessel FROM akteure"):
        ks = json.loads(r["schluessel"])
        for k in ks:
            gruppe[k] = ks
    n = 0
    for r in con.execute("SELECT a, b, zeit FROM alias_entscheidungen WHERE entscheidung='zusammen'").fetchall():
        for k, x in ((r["a"], r["b"]), (r["b"], r["a"])):
            if k not in allein:
                continue
            if r["zeit"] > allein[k]:  # später wieder zusammengeführt
                con.execute("DELETE FROM alias_entscheidungen WHERE a=? AND b='' AND entscheidung='allein'", (k,))
                del allein[k]
                n += 1
                continue
            con.execute("DELETE FROM alias_entscheidungen WHERE a=? AND b=?", (r["a"], r["b"]))
            n += 1
            rest = [y for y in gruppe.get(k, []) if y != k and y not in allein]
            if rest and x != rest[0] and x not in allein:
                p, q = sorted((rest[0], x))
                con.execute("INSERT OR IGNORE INTO alias_entscheidungen VALUES (?,?,'zusammen',?)", (p, q, r["zeit"]))
            break
    return n


def stamm_info(e, alle: dict) -> dict:
    """Was Modul 3a und der Graph von einem Stammdaten-Eintrag brauchen (Spalte akteure.stamm)."""
    zu = alle.get(e["gehoert_zu"])
    return {"eintrag": e["id"], "bezug": e["bezug"], "gehoert_zu": stammdaten.akteur_id(zu) if zu else None,
            "organisation": e["organisation"], "kennungen": stammdaten.kennungen(e),
            "woerter": stammdaten.bezugswoerter(e), "beschreibung": stammdaten.beschreibung(e, alle),
            "von": e["von"], "bis": e["bis"]}


def stamm_dokumente(con, docs, alle_werte, stamm) -> dict:
    """{dok: {eintrag_id}}: Dokumente, in denen eine Kennung eines Eintrags vorkommt – als erkannter Wert
    (Modul 2) oder wörtlich im Volltext von Modul 3a (z. B. Kennzeichen, die kein Wert sind)."""
    erg = {}
    for d in docs:
        for w in alle_werte.get(d["id"], []):
            if w.get("stamm"):
                erg.setdefault(d["id"], set()).add(w["stamm"])
    hat_fts = con.execute("SELECT 1 FROM sqlite_master WHERE name='chunks_fts'").fetchone()
    if hat_fts:
        ids = {d["id"] for d in docs}
        for e in stamm:
            for roh in e["kennungen"]:
                toks = re.findall(r"[A-Za-z0-9]+", aliase._ascii(roh))
                if len(stammdaten.kennung_norm(roh)) < stammdaten.MIN_KENNUNG:
                    continue
                q = " OR ".join(dict.fromkeys(f'"{x}"' for x in (" ".join(toks), "".join(toks))))
                for (dok,) in con.execute("SELECT DISTINCT c.dok FROM chunks_fts f JOIN chunks c ON c.id=f.rowid "
                                          "WHERE chunks_fts MATCH ?", (q,)):
                    if dok in ids:
                        erg.setdefault(dok, set()).add(e["id"])
    return erg


def aliase_bilden(con, docs, iban_je_dok, stamm=None, stamm_je_dok=None):
    nenn = {}
    for d in docs:
        liste = []
        for rolle in ("absender", "empfaenger"):
            liste += [(rolle, n) for n in aliase.nennungen(d["felder"].get(rolle), d["typ"])]
        nenn[d["id"]] = liste
    entscheidungen_bereinigen(con)  # auch für Entscheidungen, die vor diesem Fix gespeichert wurden
    ents = [tuple(r) for r in con.execute("SELECT a, b, entscheidung FROM alias_entscheidungen")]
    stamm = stamm or []
    akteure, zuordnung, vorschlaege = aliase.bilden(nenn, ents, iban_je_dok, stamm)
    eintraege = {e["id"]: e for e in stamm}
    con.execute("DELETE FROM akteure")
    con.execute("DELETE FROM dok_akteure")
    con.execute("DELETE FROM alias_vorschlaege")
    for aid, a in akteure.items():
        info = stamm_info(eintraege[a["eintrag"]], eintraege) if a.get("eintrag") else None
        con.execute("INSERT INTO akteure VALUES (?,?,?,?,?,?,?)",
                    (aid, a["art"], a["name"], json.dumps(a["aliase"], ensure_ascii=False),
                     json.dumps(a["domains"]), json.dumps(a["schluessel"], ensure_ascii=False),
                     json.dumps(info, ensure_ascii=False) if info else None))
    je_dok = {}
    for dok, liste in nenn.items():
        je_dok[dok] = []
        for rolle, n in liste:
            aid = zuordnung[n["schluessel"]]
            if (rolle, aid) not in je_dok[dok]:
                je_dok[dok].append((rolle, aid))
                con.execute("INSERT OR IGNORE INTO dok_akteure VALUES (?,?,?)", (dok, rolle, aid))
        for eid in sorted((stamm_je_dok or {}).get(dok, ())):  # über eine Kennung verknüpft
            aid = stammdaten.akteur_id(eintraege[eid])
            if aid not in {a for _, a in je_dok[dok]}:
                je_dok[dok].append(("betrifft", aid))
                con.execute("INSERT OR IGNORE INTO dok_akteure VALUES (?,?,?)", (dok, "betrifft", aid))
    con.executemany("INSERT OR REPLACE INTO alias_vorschlaege VALUES (?,?,?,?)", vorschlaege)
    con.commit()
    return akteure, je_dok, len(vorschlaege)


# ---------- .md ergänzen ----------

def _fundstelle(w):
    q = "Mail" if w["quelle"] == "original" and not w.get("seite") else \
        ("" if w["quelle"] == "original" else f"Anhang {w['quelle'].removeprefix('anhang-')}")
    s = f"S. {w['seite']}" if w.get("seite") else ""
    return ", ".join(x for x in (q, s) if x)


def _zelle(s):
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def _wert_text(w):
    if w.get("wert") is None:
        return "?" + (" (" + " oder ".join(w["optionen"]) + ")" if w.get("optionen") else "")
    return f"{w['wert']} {w['waehrung']}" if w.get("waehrung") else w["wert"]


def _fm_werte(ws):
    erg = []
    for w in ws:
        x = {"id": w["id"], "art": w["art"]}
        for k in ("typ", "roh", "wert", "waehrung", "quelle", "seite", "berechnet", "pruefen", "grund",
                  "optionen", "geprueft"):
            if w.get(k) is not None and w.get(k) is not False:
                x[k] = w[k]
        erg.append(x)
    return erg


WERTE_ABSCHNITT = re.compile(r"\n# Werte\n.*?(?=\n# Notizen\b)", re.S)


def md_ergaenzen(cfg, d, ws, beteiligte, akteure) -> bool:
    """x-doku-werte, x-doku-akteure und Abschnitt `# Werte` in die .md von Modul 1 eintragen.
    Gibt True zurück, wenn die Datei geändert wurde."""
    pfad = cfg.ablage / d["md_pfad"]
    if not pfad.exists():
        return False
    text = pfad.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return False
    fm = yaml.safe_load(m[1]) or {}
    body = text[m.end():]
    ordner = pfad.parent

    fm.pop("x-doku-werte", None)
    fm.pop("x-doku-akteure", None)
    if beteiligte:
        fm["x-doku-akteure"] = [{"rolle": r, "id": aid, "name": akteure[aid]["name"],
                                 "link": rel_link(ordner, cfg.ablage / AKTEURE / (aid + ".md"))}
                                for r, aid in beteiligte]
    if ws:
        fm["x-doku-werte"] = _fm_werte(ws)
    # draft, solange etwas zu prüfen ist (Modul 1: Felder, Fehler, Unsortiert; Modul 2: unklare Werte)
    offen = fm.get("x-doku-pruefen") or fm.get("x-doku-fehler") or fm.get("x-doku-thema") == "Unsortiert" \
        or any(w.get("pruefen") for w in ws)
    fm["status"] = "stable" if fm.get("verified") or not offen else "draft"

    teil = ["", "# Werte", ""]
    if beteiligte:
        rollen = {"absender": "Absender", "empfaenger": "Empfänger", "betrifft": "betrifft"}
        teil.append(" · ".join(f"{rollen[r]}: [{akteure[aid]['name'].replace(']', ')')}]"
                               f"({rel_link(ordner, cfg.ablage / AKTEURE / (aid + '.md'))})"
                               for r, aid in beteiligte))
        teil.append("")
    if ws:
        teil += ["| Nr | Art | Wert | Rohwert | Fundstelle |", "|---|---|---|---|---|"]
        for w in ws:
            art = ART_NAME[w["art"]] + (f" ({w['typ']})" if w.get("typ") else "")
            warn = " ⚠" if w.get("pruefen") else ""
            teil.append(f"| {w['nr']} | {art} | {_zelle(_wert_text(w))}{warn} | {_zelle(w['roh'])} "
                        f"| {_fundstelle(w)} |")
    else:
        teil.append("*(keine Werte erkannt)*")
    neu_body = WERTE_ABSCHNITT.sub("", body)
    i = neu_body.rfind("\n# Notizen")
    if i < 0:
        neu_body = neu_body.rstrip("\n") + "\n" + "\n".join(teil) + "\n"
    else:
        neu_body = neu_body[:i] + "\n".join(teil) + "\n" + neu_body[i:]
    neu = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000) + "---\n" + neu_body
    if neu == text:
        return False
    atomar(pfad, neu)
    return True


# ---------- Akteur-Seiten ----------

def akteur_seiten(cfg, akteure, docs, je_dok) -> int:
    """Eine OKF-Seite je Akteur, dazu akteure/index.md. Nicht mehr vorhandene Seiten werden entfernt,
    außer sie enthalten eigene Notizen. Gibt die Zahl geschriebener Dateien zurück."""
    wurzel = cfg.ablage / AKTEURE
    dok_von = {d["id"]: d for d in docs}
    je_akteur = {}
    for dok, liste in je_dok.items():
        for rolle, aid in liste:
            je_akteur.setdefault(aid, []).append((rolle, dok_von[dok]))
    geschrieben = 0
    for aid, a in akteure.items():
        pfad = wurzel / (aid + ".md")
        alt_fm, notizen = _bestehend(pfad)
        info = a.get("stamm_info")
        fm = {"type": a["art"], "title": a["name"],
              "description": f"{a['art']} mit {len(a['aliase'])} Schreibweise"
                             f"{'' if len(a['aliase']) == 1 else 'n'} in {len(je_akteur.get(aid, []))} Dokumenten.",
              "tags": ["akteur", a["art"].lower()],
              "x-doku-aliase": a["aliase"]}
        if a["domains"]:
            fm["x-doku-domains"] = a["domains"]
        if info:
            fm["x-doku-stammdaten"] = {k: v for k, v in info.items() if k in ("bezug", "gehoert_zu", "von", "bis") and v}
        for k, v in alt_fm.items():  # fremde Schlüssel erhalten (OKF)
            if k not in fm and k not in ("generated",):
                fm[k] = v
        zeilen = [f"# {a['name']}", ""]
        if info:
            zeilen += [f"*Aus den Stammdaten:* {info['beschreibung']}", ""]
            if info["gehoert_zu"] in akteure:
                zu = akteure[info["gehoert_zu"]]
                zeilen += [f"Gehört zu: [{zu['name'].replace(']', ')')}]"
                           f"({rel_link(pfad.parent, wurzel / (info['gehoert_zu'] + '.md'))})", ""]
        zeilen += ["## Schreibweisen", ""] + [f"* {s}" for s in a["aliase"]]
        zeilen += ["", "## Dokumente", ""]
        for rolle, d in sorted(je_akteur.get(aid, []), key=lambda x: x[1]["felder"].get("datum") or "",
                               reverse=True):
            titel = (d["felder"].get("betreff") or Path(d["nas_pfad"]).stem).replace("]", ")")
            zeilen.append(f"* {d['felder'].get('datum') or 'ohne Datum'}: [{titel}]"
                          f"({rel_link(pfad.parent, cfg.ablage / d['md_pfad'])})"
                          f" ({ROLLE[rolle]})")
        zeilen += ["", "# Notizen", "", notizen, ""]
        text = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000) + "---\n\n" \
            + "\n".join(zeilen)
        if not pfad.exists() or pfad.read_text(encoding="utf-8") != text:
            atomar(pfad, text)
            geschrieben += 1
    # verwaiste Seiten
    if wurzel.is_dir():
        for p in wurzel.rglob("*.md"):
            rel = p.relative_to(wurzel).with_suffix("").as_posix()
            if p.name != "index.md" and rel not in akteure and not _bestehend(p)[1]:
                p.unlink()
    idx = ["# Akteure", ""]
    for art, ordner in stammdaten.ORDNER.items():
        liste = sorted(((aid, a) for aid, a in akteure.items() if a["art"] == art), key=lambda x: x[1]["name"].lower())
        if liste:
            idx += [f"## {ordner.capitalize().replace('ae', 'ä')}", ""]
            idx += [f"* [{a['name'].replace(']', ')')}]({quote(aid)}.md) - {len(je_akteur.get(aid, []))} Dokumente"
                    for aid, a in liste]
            idx.append("")
    p = wurzel / "index.md"
    text = "\n".join(idx)
    if not p.exists() or p.read_text(encoding="utf-8") != text:
        atomar(p, text)
    return geschrieben


# ---------- Lauf ----------

def lauf(cfg, log=print) -> dict:
    """Modul 2 für alle abgelegten Dokumente. Werte kommen aus dem Cache, wenn sich nichts geändert hat."""
    con = verbinden(cfg.db_pfad)
    try:
        stamm = stammdaten.laden(cfg)
    except stammdaten.StammdatenFehler as e:
        log(f"Modul 2 übersprungen: {e}")
        return {"fehler": str(e)}
    kenn = stamm_kennungen(stamm)
    docs = _dokumente(con)
    zahlen = {"werte_neu": 0, "werte": 0, "werte_pruefen": 0, "dokumente_pruefen": 0, "akteure": 0,
              "vorschlaege": 0, "md_geaendert": 0, "akteur_seiten": 0}
    alle_werte, iban_je_dok = {}, {}
    for d in docs:
        ws, neu = werte_rechnen(cfg, con, d, kenn)
        zahlen["werte_neu"] += neu
        alle_werte[d["id"]] = ws
        iban_je_dok[d["id"]] = {w["wert"] for w in ws if w["art"] == "iban" and w.get("wert") and not w.get("pruefen")}
    con.commit()
    stamm_je_dok = stamm_dokumente(con, docs, alle_werte, stamm)
    akteure, je_dok, zahlen["vorschlaege"] = aliase_bilden(con, docs, iban_je_dok, stamm, stamm_je_dok)
    zahlen["akteure"] = len(akteure)
    zahlen["stammdaten"] = len(stamm)
    zahlen["stamm_dokumente"] = len(stamm_je_dok)
    eintraege = {e["id"]: e for e in stamm}
    for a in akteure.values():
        if a.get("eintrag"):
            a["stamm_info"] = stamm_info(eintraege[a["eintrag"]], eintraege)
    for d in docs:
        ws = alle_werte[d["id"]]
        zahlen["werte"] += len(ws)
        p = sum(bool(w.get("pruefen")) for w in ws)
        zahlen["werte_pruefen"] += p
        zahlen["dokumente_pruefen"] += bool(p)
        # .md nur lesen, wenn sie sich seit dem letzten Ergänzen geändert hat oder neue Werte/Akteure da sind
        beteiligte = je_dok.get(d["id"], [])
        pfad = cfg.ablage / d["md_pfad"]
        if not pfad.exists():
            continue
        inhalt = [ws, beteiligte, [akteure[a]["name"] for _, a in beteiligte]]
        alt = con.execute("SELECT md_stand FROM dok_werte WHERE id=?", (d["id"],)).fetchone()
        if alt and alt["md_stand"] == _md_stand(pfad, inhalt):
            continue
        zahlen["md_geaendert"] += md_ergaenzen(cfg, d, ws, beteiligte, akteure)
        con.execute("UPDATE dok_werte SET md_stand=? WHERE id=?", (_md_stand(pfad, inhalt), d["id"]))
    con.commit()
    zahlen["akteur_seiten"] = akteur_seiten(cfg, akteure, docs, je_dok)
    log(f"Modul 2: {zahlen}")
    return zahlen
