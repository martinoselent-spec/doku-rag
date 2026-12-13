"""Modul 3a: exakte Suche. Liest nur Ergebnisse von Modul 1 und 2 (doku.sqlite, arbeit/lesung/, Ablage/) und
schreibt seine eigenen dazu:

- Chunks (Tabelle `chunks`, Volltext `chunks_fts`) und Embeddings (Tabelle `embeddings`, Cache je Eingabe-Hash),
- Beziehungen mit wörtlichem Beleg (Tabelle `beziehungen`), in der .md als `x-doku-beziehungen` und `# Beziehungen`,
- Unbelegtes und gescheiterte LLM-Antworten nach „Prüfen“ (Modul 3).

Idempotent und wiederaufnehmbar: Jedes Dokument wird einzeln in einer Transaktion gespeichert. Ein Dokument wird nur
neu bearbeitet, wenn sich seine Eingabe (Text, Kopf, Modell, Parameter) geändert hat. Nach einem Abbruch macht der
nächste Lauf dort weiter, wo der letzte aufgehört hat. Ein Lauf auf einmal (Sperrdatei arbeit/modul3.lock).
"""

import fcntl
import hashlib
import json
import re
import sqlite3
import struct
import time
from contextlib import contextmanager
from pathlib import Path

import yaml

from . import beziehungen as bez
from . import chunks as ch
from . import db, llm, modul2, okf, werte
from .schreiben import atomar, rel_link

CHUNK_VERSION = 2  # 2: Textbausteine (Vertraulichkeitshinweise) werden ausgelassen
AKTEURE = "akteure"
MAX_VERSUCHE = 3          # LLM-Versuche je Dokument über alle Läufe
MAX_AUSFAELLE = 3         # so viele Verbindungsfehler in Folge brechen den Lauf ab

STANDARD = {
    "llm_url": "http://127.0.0.1:11434/v1",
    "llm_modell": "doku-qwen3-4b",
    "llm_max_tokens": 2000,
    "llm_max_zeichen": 12000,
    "llm_timeout": 900,
    "embed_url": "http://127.0.0.1:11434/v1",
    "embed_modell": "bge-m3",
    "embed_dim": 1024,
    "embed_stapel": 16,
    "ziel_tokens": 450,
    "max_tokens": 600,
    "min_tokens": 120,
    "zeichen_je_token": 3.5,
    "kandidaten": 50,
    "rrf_k": 60,
    "top": 10,
    "dubletten_aehnlich": 0.85,  # Wortüberlappung (Jaccard), ab der zwei Treffer gleichen Datums als Dublette gelten
    "zeit_kandidaten": 30,  # „letzte/neueste“: so viele beste Dokumente werden nach Datum umsortiert …
    "zeit_anteil": 0.6,  # … sofern ihr Wert mindestens dieser Anteil des besten ist
    "zitat_gewicht": 0.8,  # Faktor für zitierte ältere Mails in einer Antwort (1 = wie eigener Text)
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, dok TEXT, nr INTEGER, quelle TEXT, seite_von INTEGER, seite_bis INTEGER,
    art TEXT, text TEXT, kopf TEXT, embed_hash TEXT
);
CREATE INDEX IF NOT EXISTS chunks_dok ON chunks(dok);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(kopf, text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS chunk_stand (dok TEXT PRIMARY KEY, eingabe TEXT, zeit TEXT);
CREATE TABLE IF NOT EXISTS embeddings (hash TEXT PRIMARY KEY, modell TEXT, vektor BLOB);
CREATE TABLE IF NOT EXISTS bez_stand (
    dok TEXT PRIMARY KEY, eingabe TEXT, status TEXT,   -- ok | fehler
    fehler TEXT, versuche INTEGER DEFAULT 0, gekuerzt INTEGER, sekunden REAL, md_stand TEXT, zeit TEXT
);
CREATE TABLE IF NOT EXISTS beziehungen (
    id INTEGER PRIMARY KEY, dok TEXT, nr INTEGER, schluessel TEXT,
    subjekt TEXT, subjekt_akteur TEXT, relation TEXT, objekt TEXT, objekt_akteur TEXT,
    beleg TEXT, quelle TEXT, seite INTEGER,
    status TEXT,                                       -- belegt | pruefen | bestaetigt | verworfen
    grund TEXT
);
CREATE INDEX IF NOT EXISTS bez_dok ON beziehungen(dok);
CREATE TABLE IF NOT EXISTS bez_entscheidungen (
    dok TEXT, schluessel TEXT, entscheidung TEXT, zeit TEXT,   -- bestaetigt | verworfen
    subjekt TEXT, relation TEXT, objekt TEXT, beleg TEXT, quelle TEXT, seite INTEGER,   -- die entschiedene Beziehung
    PRIMARY KEY (dok, schluessel)
);
"""
_INHALT = ("subjekt", "relation", "objekt", "beleg", "quelle", "seite")


def einstellungen(cfg) -> dict:
    return {**STANDARD, **cfg.daten.get("modul3", {})}


def verbinden(pfad):
    con = modul2.verbinden(pfad)  # Akteure und Aliase aus Modul 2
    con.executescript(SCHEMA)
    spalten = {r[1] for r in con.execute("PRAGMA table_info(bez_entscheidungen)")}
    for k in _INHALT:  # ältere Datenbanken: Entscheidungen hatten nur den Schlüssel
        if k not in spalten:
            con.execute(f"ALTER TABLE bez_entscheidungen ADD COLUMN {k} {'INTEGER' if k == 'seite' else 'TEXT'}")
    con.commit()
    return con


def _sha(*teile) -> str:
    return hashlib.sha256("\x1f".join(str(t) for t in teile).encode()).hexdigest()


@contextmanager
def sperre(cfg):
    """Nur ein Lauf von Modul 3 gleichzeitig. Wirft BlockingIOError, wenn schon einer läuft."""
    cfg.arbeit.mkdir(parents=True, exist_ok=True)
    with open(cfg.arbeit / "modul3.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def laeuft(cfg) -> bool:
    """Hält gerade ein Lauf die Sperre? (ohne sie zu übernehmen)"""
    try:
        with sperre(cfg):
            return False
    except BlockingIOError:
        return True


def status(cfg, con) -> dict:
    """Kennzahlen für die Weboberfläche, nur Anzahlen."""
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    z = {"laeuft": laeuft(cfg), "dokumente": len(_dokumente(con)),
         "mit_chunks": q("SELECT count(*) FROM chunk_stand"), "chunks": q("SELECT count(*) FROM chunks"),
         "ausgewertet": q("SELECT count(*) FROM bez_stand WHERE status='ok'"),
         "fehler": q("SELECT count(*) FROM bez_stand WHERE status='fehler'"),
         "belegt": q("SELECT count(*) FROM beziehungen WHERE status IN ('belegt','bestaetigt')"),
         "pruefen": q("SELECT count(*) FROM beziehungen WHERE status='pruefen'"), "ende": None}
    log = cfg.arbeit / "modul3.log"
    if log.exists():
        zeilen = log.read_text(encoding="utf-8").strip().splitlines()
        if zeilen:
            z["ende"] = zeilen[-1].split(" ", 1)[0]
    return z


def _dokumente(con):
    sql = "SELECT id FROM dokumente WHERE md_pfad IS NOT NULL AND status IN ('fertig','pruefen') ORDER BY id"
    return [db.dok(con, r["id"]) for r in con.execute(sql)]


def _lesung(cfg, doc_id):
    p = cfg.arbeit / "lesung" / f"{doc_id}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def kopf(d: dict) -> str:
    f = d["felder"]
    teile = [("Datum", f.get("datum")), ("Absender", f.get("absender")), ("Empfänger", f.get("empfaenger")),
             ("Betreff", f.get("betreff")), ("Thema", f.get("thema"))]
    return " | ".join(f"{k}: {v}" for k, v in teile if v)


# ---------- Chunks und Embeddings ----------

class Embeddings:
    """Embeddings je Eingabe-Hash (Modell + Text) zwischengespeichert; nie doppelt berechnet."""

    def __init__(self, c, con):
        self.e = llm.Einbetter(c)
        self.con = con
        self.stapel = c["embed_stapel"]
        self.berechnet = self.aus_cache = 0

    def hash(self, text: str) -> str:
        return _sha(self.e.modell, text)

    def sicherstellen(self, texte: list[str]) -> list[str]:
        """Hashes der Texte; fehlende Vektoren werden berechnet und gespeichert."""
        hashes = [self.hash(t) for t in texte]
        fehlend = {}
        for h, t in zip(hashes, texte):
            if h not in fehlend and not self.con.execute("SELECT 1 FROM embeddings WHERE hash=?", (h,)).fetchone():
                fehlend[h] = t
        self.aus_cache += len(texte) - len(fehlend)
        offen = list(fehlend.items())
        for i in range(0, len(offen), self.stapel):
            teil = offen[i:i + self.stapel]
            vs = self.e.vektoren([t for _, t in teil])
            with self.con:
                for (h, _), v in zip(teil, vs):
                    self.con.execute("INSERT OR REPLACE INTO embeddings VALUES (?,?,?)",
                                     (h, self.e.modell, struct.pack(f"{len(v)}f", *v)))
            self.berechnet += len(teil)
        return hashes


def chunks_dokument(cfg, con, c, d, emb: Embeddings, packer: ch.Packer) -> str:
    """Chunks und Embeddings eines Dokuments auf Stand bringen. Rückgabe: neu | unveraendert | ohne_text."""
    lesung = _lesung(cfg, d["id"])
    stuecke = list(werte.stuecke(lesung)) if lesung else []
    k = kopf(d)
    eingabe = _sha(CHUNK_VERSION, packer.ziel, packer.max, packer.min, packer.zjt, emb.e.modell, k,
                   json.dumps(stuecke, ensure_ascii=False))
    alt = con.execute("SELECT eingabe FROM chunk_stand WHERE dok=?", (d["id"],)).fetchone()
    if alt and alt["eingabe"] == eingabe:
        return "unveraendert"
    liste = ch.chunks(stuecke, packer)
    hashes = emb.sicherstellen([f"{k}\n\n{x['text']}" for x in liste])  # vor der Transaktion (dauert)
    with con:
        _chunks_entfernen(con, d["id"])
        for i, (x, h) in enumerate(zip(liste, hashes), 1):
            cur = con.execute("INSERT INTO chunks (dok, nr, quelle, seite_von, seite_bis, art, text, kopf, embed_hash) "
                              "VALUES (?,?,?,?,?,?,?,?,?)", (d["id"], i, x["quelle"], x["seite_von"], x["seite_bis"],
                                                             x["art"], x["text"], k, h))
            con.execute("INSERT INTO chunks_fts (rowid, kopf, text) VALUES (?,?,?)", (cur.lastrowid, k, x["text"]))
        con.execute("INSERT OR REPLACE INTO chunk_stand VALUES (?,?,?)", (d["id"], eingabe, db.jetzt()))
    return "neu" if liste else "ohne_text"


def _chunks_entfernen(con, doc_id):
    for (cid,) in con.execute("SELECT id FROM chunks WHERE dok=?", (doc_id,)).fetchall():
        con.execute("DELETE FROM chunks_fts WHERE rowid=?", (cid,))
    con.execute("DELETE FROM chunks WHERE dok=?", (doc_id,))


def entfernen(con, doc_id):
    """Alles von Modul 3 zu einem Dokument löschen (Dokument gelöscht oder nicht mehr abgelegt)."""
    with con:
        _chunks_entfernen(con, doc_id)
        for t in ("chunk_stand", "bez_stand", "beziehungen"):
            con.execute(f"DELETE FROM {t} WHERE dok=?", (doc_id,))


# ---------- Beziehungen ----------

def akteure_laden(con) -> dict:
    erg = {}
    for r in con.execute("SELECT id, art, name, aliase, stamm FROM akteure"):
        erg[r["id"]] = {"art": r["art"], "name": r["name"], "aliase": json.loads(r["aliase"] or "[]"),
                        "stamm": json.loads(r["stamm"]) if r["stamm"] else None}
    return erg


def bez_schluessel(b: dict) -> str:
    """Fester Schlüssel einer Beziehung, an dem deine Entscheidung hängt (auch nach einem Neulauf)."""
    return _sha(bez.norm(b["subjekt"]), b["relation"], bez.norm(b["objekt"]), bez.norm(b["beleg"]))[:16]


def prompt_akteure(con, doc_id, akteure) -> list[str]:
    """Bekannte Beteiligte für den Prompt: Absender und Empfänger mit Namen, dazu über eine Kennung verknüpfte
    Einträge aus den Stammdaten mit kurzer Beschreibung (z. B. Fahrzeug mit Kennzeichen). Ohne solche Einträge
    bleibt der Prompt wie vor den Stammdaten, damit nicht alle Dokumente neu ausgewertet werden."""
    namen, extra = [], []
    for r in con.execute("SELECT rolle, akteur FROM dok_akteure WHERE dok=? ORDER BY rolle", (doc_id,)):
        a = akteure.get(r["akteur"])
        if not a:
            continue
        if r["rolle"] == "betrifft":
            extra.append((a.get("stamm") or {}).get("beschreibung") or a["name"])
        else:
            namen.append(a["name"])
    return namen + extra


def veraltet(cfg, con=None) -> int:
    """Wie viele Dokumente der nächste Lauf von Modul 3a (Beziehungen) neu an das LLM gibt, weil sich ihr Prompt
    geändert hat (z. B. nach einer Änderung der Stammdaten). Ohne LLM, nur Anzahl."""
    con = con or verbinden(cfg.db_pfad)
    c = einstellungen(cfg)
    akteure = akteure_laden(con)
    stand = {r["dok"]: r["eingabe"] for r in con.execute("SELECT dok, eingabe FROM bez_stand")}
    n = 0
    for d in _dokumente(con):
        if d["id"] not in stand:
            continue
        lesung = _lesung(cfg, d["id"])
        stuecke = list(werte.stuecke(lesung)) if lesung else []
        text, _ = bez.eingabetext(stuecke, kopf(d), c["llm_max_zeichen"])
        p = bez.prompt(text, prompt_akteure(con, d["id"], akteure))
        n += _sha(bez.PROMPT_VERSION, c["llm_modell"], p) != stand[d["id"]]
    return n


def beziehungen_dokument(cfg, con, c, d, modell: llm.Llm, idx: dict, akteure: dict) -> str:
    """Beziehungen eines Dokuments. Rückgabe: neu | unveraendert | ohne_text | fehler | aufgegeben."""
    lesung = _lesung(cfg, d["id"])
    stuecke = list(werte.stuecke(lesung)) if lesung else []
    if not any(t.strip() for _, _, t in stuecke):
        return "ohne_text"
    text, gekuerzt = bez.eingabetext(stuecke, kopf(d), c["llm_max_zeichen"])
    p = bez.prompt(text, prompt_akteure(con, d["id"], akteure))
    eingabe = _sha(bez.PROMPT_VERSION, modell.modell, p)
    alt = con.execute("SELECT eingabe, status, versuche FROM bez_stand WHERE dok=?", (d["id"],)).fetchone()
    if alt and alt["eingabe"] == eingabe:
        if alt["status"] == "ok":
            return "unveraendert"
        if alt["versuche"] >= MAX_VERSUCHE:
            return "aufgegeben"
    versuche = (alt["versuche"] if alt and alt["eingabe"] == eingabe else 0) + 1
    t0 = time.time()
    try:
        try:
            antwort, _ = modell.json(p, bez.SCHEMA)
        except (llm.NichtErreichbar, llm.AntwortZuLang):
            raise
        except llm.LlmFehler:
            antwort, _ = modell.json(p, bez.SCHEMA)  # ein zweiter Versuch
    except llm.NichtErreichbar:
        raise
    except llm.LlmFehler as e:
        if isinstance(e, llm.AntwortZuLang):
            versuche = MAX_VERSUCHE  # gleiche Eingabe, gleiche Antwort: nicht wiederholen
        with con:
            con.execute("INSERT OR REPLACE INTO bez_stand (dok, eingabe, status, fehler, versuche, gekuerzt, sekunden, "
                        "md_stand, zeit) VALUES (?,?,?,?,?,?,?,NULL,?)",
                        (d["id"], eingabe, "fehler", str(e)[:300], versuche, int(gekuerzt),
                         round(time.time() - t0, 1), db.jetzt()))
        return "fehler"
    liste = bez.auswerten(antwort, stuecke, idx)
    for b in liste:
        b["schluessel"] = bez_schluessel(b)
    with con:
        liste = entscheidungen_anwenden(con, d["id"], liste, idx)
        for b in liste:
            if b["status"] == "belegt" and bez.stamm_konflikt(b, akteure):
                b.update(status="pruefen", grund=bez.KONFLIKT)
        _bez_schreiben(con, d["id"], liste)
        con.execute("INSERT OR REPLACE INTO bez_stand (dok, eingabe, status, fehler, versuche, gekuerzt, sekunden, "
                    "md_stand, zeit) VALUES (?,?,'ok',NULL,?,?,?,NULL,?)",
                    (d["id"], eingabe, versuche, int(gekuerzt), round(time.time() - t0, 1), db.jetzt()))
    return "neu"


def _bez_schreiben(con, doc_id, liste):
    con.execute("DELETE FROM beziehungen WHERE dok=?", (doc_id,))
    for i, b in enumerate(liste, 1):
        con.execute("INSERT INTO beziehungen (dok, nr, schluessel, subjekt, subjekt_akteur, relation, objekt, "
                    "objekt_akteur, beleg, quelle, seite, status, grund) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (doc_id, i, b["schluessel"], b["subjekt"], b["subjekt_akteur"], b["relation"], b["objekt"],
                     b["objekt_akteur"], b["beleg"], b["quelle"], b["seite"], b["status"], b.get("grund")))


def _aussage(b, idx) -> tuple:
    """Was eine Beziehung sagt, ohne den Wortlaut des Belegs: Relation und beide Seiten (Akteur, sonst Name)."""
    return (b["relation"], bez.akteur_von(b["subjekt"], idx) or bez.norm(b["subjekt"] or ""),
            bez.akteur_von(b["objekt"], idx) or bez.norm(b["objekt"] or ""))


def entscheidungen_anwenden(con, doc_id, liste, idx) -> list:
    """Deine Entscheidungen auf (neu erzeugte) Beziehungen übertragen. Erst über den Schlüssel, sonst über die
    Aussage, denn bei einem Neulauf gibt das LLM den Beleg oft mit etwas anderen Worten wieder. Die Entscheidung
    wandert dann auf den neuen Schlüssel. Bestätigtes, das das LLM diesmal nicht liefert, bleibt mit dem alten
    Beleg stehen. Gibt die (ggf. ergänzte) Liste zurück; jeder Eintrag braucht „schluessel“."""
    offen = {r["schluessel"]: dict(r) for r in con.execute(
        "SELECT * FROM bez_entscheidungen WHERE dok=?", (doc_id,))}
    for b in liste:
        if b["schluessel"] in offen:
            b.update(status=offen.pop(b["schluessel"])["entscheidung"], grund=None)
    nach_aussage = {}
    for e in offen.values():
        if e["relation"]:
            nach_aussage.setdefault(_aussage(e, idx), []).append(e)
    for b in liste:
        if b["status"] in ("bestaetigt", "verworfen") or not nach_aussage.get(_aussage(b, idx)):
            continue
        e = nach_aussage[_aussage(b, idx)].pop(0)
        del offen[e["schluessel"]]
        b.update(status=e["entscheidung"], grund=None)
        con.execute("UPDATE OR REPLACE bez_entscheidungen SET schluessel=?, beleg=?, quelle=?, seite=? "
                    "WHERE dok=? AND schluessel=?",
                    (b["schluessel"], b["beleg"], b["quelle"], b["seite"], doc_id, e["schluessel"]))
    for e in offen.values():
        if e["entscheidung"] == "bestaetigt" and e["relation"]:
            liste.append({**{k: e[k] for k in _INHALT}, "schluessel": e["schluessel"], "status": "bestaetigt",
                          "subjekt_akteur": bez.akteur_von(e["subjekt"], idx), "grund": None,
                          "objekt_akteur": bez.akteur_von(e["objekt"], idx)})
    return liste


def entscheiden(con, doc_id, schluessel, entscheidung):
    """entscheidung: bestaetigt | verworfen | None (zurücknehmen)."""
    with con:
        if entscheidung:
            r = con.execute(f"SELECT {', '.join(_INHALT)} FROM beziehungen WHERE dok=? AND schluessel=?",
                            (doc_id, schluessel)).fetchone()
            inhalt = [r[k] for k in _INHALT] if r else [None] * len(_INHALT)
            con.execute(f"INSERT OR REPLACE INTO bez_entscheidungen (dok, schluessel, entscheidung, zeit, "
                        f"{', '.join(_INHALT)}) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (doc_id, schluessel, entscheidung, db.jetzt(), *inhalt))
        else:
            con.execute("DELETE FROM bez_entscheidungen WHERE dok=? AND schluessel=?", (doc_id, schluessel))
        for r in con.execute("SELECT id, quelle FROM beziehungen WHERE dok=? AND schluessel=?",
                             (doc_id, schluessel)).fetchall():
            status = entscheidung or ("belegt" if r["quelle"] else "pruefen")
            con.execute("UPDATE beziehungen SET status=? WHERE id=?", (status, r["id"]))


def entscheidungen_reparieren(cfg, con, sicherungen=(), log=print) -> dict:
    """Für Entscheidungen von vor diesem Fix, die nur den Schlüssel kannten: die entschiedene Beziehung aus der
    Datenbank oder aus Sicherungen (neueste zuerst) nachtragen und die Entscheidungen neu anwenden. Ohne LLM."""
    z = {"ohne_inhalt": 0, "nachgetragen": 0, "dokumente_geaendert": 0}
    quellen = [con] + [sqlite3.connect(f"file:{p}?mode=ro", uri=True) for p in sicherungen]
    for q in quellen[1:]:
        q.row_factory = sqlite3.Row
    leer = con.execute("SELECT dok, schluessel FROM bez_entscheidungen WHERE relation IS NULL").fetchall()
    z["ohne_inhalt"] = len(leer)
    with con:
        for e in leer:
            for q in quellen:
                r = q.execute(f"SELECT {', '.join(_INHALT)} FROM beziehungen WHERE dok=? AND schluessel=?",
                              (e["dok"], e["schluessel"])).fetchone()
                if r:
                    con.execute(f"UPDATE bez_entscheidungen SET {', '.join(k + '=?' for k in _INHALT)} "
                                "WHERE dok=? AND schluessel=?", (*[r[k] for k in _INHALT], e["dok"], e["schluessel"]))
                    z["nachgetragen"] += 1
                    break
    akteure = akteure_laden(con)
    idx = bez.akteur_index(akteure)
    geaendert = []
    with con:
        for (doc_id,) in con.execute("SELECT DISTINCT dok FROM bez_entscheidungen").fetchall():
            if not con.execute("SELECT 1 FROM bez_stand WHERE dok=?", (doc_id,)).fetchone():
                continue
            liste = dok_beziehungen(con, doc_id)
            vorher = [(b["schluessel"], b["status"]) for b in liste]
            for b in liste:  # Status ohne passende Entscheidung: wie vom LLM
                if b["status"] in ("bestaetigt", "verworfen"):
                    b["status"] = "belegt" if b["quelle"] else "pruefen"
            liste = entscheidungen_anwenden(con, doc_id, liste, idx)
            if [(b["schluessel"], b["status"]) for b in liste] != vorher:
                _bez_schreiben(con, doc_id, liste)
                geaendert.append(doc_id)
    z["dokumente_geaendert"] = len(geaendert)
    docs = [d for d in _dokumente(con) if d["id"] in set(geaendert)]
    z["md_geaendert"] = md_alle(cfg, con, docs, akteure)
    log(f"Entscheidungen: {z['ohne_inhalt']} ohne Inhalt, {z['nachgetragen']} nachgetragen, "
        f"{z['dokumente_geaendert']} Dokumente neu zugeordnet, {z['md_geaendert']} .md geändert")
    return z


def dok_beziehungen(con, doc_id) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM beziehungen WHERE dok=? ORDER BY nr", (doc_id,))]


def pruefen_je_dok(con) -> dict:
    """{dok: [Gründe]} für die Liste „Prüfen“ (Modul 3)."""
    erg = {}
    for r in con.execute("SELECT dok, grund, count(*) n FROM beziehungen WHERE status='pruefen' GROUP BY dok, grund"):
        erg.setdefault(r["dok"], []).append(f"Beziehung: {r['grund']}" + (f" ({r['n']})" if r["n"] > 1 else ""))
    for r in con.execute("SELECT dok FROM bez_stand WHERE status='fehler'"):
        erg.setdefault(r["dok"], []).append("Beziehungen: LLM-Antwort unbrauchbar")
    return erg


# ---------- .md ergänzen ----------

ABSCHNITT = re.compile(r"\n# Beziehungen\n.*?(?=\n# (?:Werte|Notizen)\b)", re.S)


def _fundstelle(b):
    if not b["quelle"]:
        return "von dir bestätigt"
    q ="Mail" if b["quelle"] == "original" and not b.get("seite") else \
        ("" if b["quelle"] == "original" else f"Anhang {b['quelle'].removeprefix('anhang-')}")
    s = f"S. {b['seite']}" if b.get("seite") else ""
    return ", ".join(x for x in (q, s) if x)


def _zelle(s):
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def md_ergaenzen(cfg, d, liste, akteure) -> bool:
    """x-doku-beziehungen und `# Beziehungen` (nur belegte und bestätigte) in die .md eintragen.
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
    gueltig = [b for b in liste if b["status"] in ("belegt", "bestaetigt")]

    def name(b, rolle):
        aid = b[f"{rolle}_akteur"]
        if aid and aid in akteure:
            return f"[{akteure[aid]['name'].replace(']', ')')}]({rel_link(ordner, cfg.ablage / AKTEURE / (aid + '.md'))})"
        return _zelle(b[rolle])

    fm.pop("x-doku-beziehungen", None)
    if gueltig:
        fm["x-doku-beziehungen"] = [
            {k: v for k, v in (("subjekt", b["subjekt"]), ("subjekt_akteur", b["subjekt_akteur"]),
                               ("relation", b["relation"]), ("objekt", b["objekt"]),
                               ("objekt_akteur", b["objekt_akteur"]), ("beleg", b["beleg"]),
                               ("quelle", b["quelle"]), ("seite", b["seite"]),
                               ("geprueft", b["status"] == "bestaetigt" or None)) if v}
            for b in gueltig]
    # Schlüssel von Modul 2 bleiben am Ende (Modul 2 hängt sie bei jedem Lauf neu an), sonst wechselt die Reihenfolge
    hinten = ("x-doku-akteure", "x-doku-werte")
    fm = {**{k: v for k, v in fm.items() if k not in hinten}, **{k: fm[k] for k in hinten if k in fm}}
    neu_body = ABSCHNITT.sub("", body)
    if gueltig:
        teil = ["", "# Beziehungen", "", "| Wer/was | Beziehung | Wen/was | Beleg (wörtlich) | Fundstelle |",
                "|---|---|---|---|---|"]
        for b in gueltig:
            teil.append(f"| {name(b, 'subjekt')} | {bez.RELATION_TEXT[b['relation']]} | {name(b, 'objekt')} "
                        f"| „{_zelle(b['beleg'])}“ | {_fundstelle(b)} |")
        for marke in ("\n# Werte\n", "\n# Notizen"):
            i = neu_body.rfind(marke)
            if i >= 0:
                neu_body = neu_body[:i] + "\n".join(teil) + "\n" + neu_body[i:]
                break
        else:
            neu_body = neu_body.rstrip("\n") + "\n" + "\n".join(teil) + "\n"
    neu = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000) + "---\n" + neu_body
    if neu == text:
        return False
    atomar(pfad, neu)
    return True


def _md_stand(pfad: Path, inhalt) -> str:
    st = pfad.stat()
    h = hashlib.sha256(json.dumps(inhalt, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    return f"{st.st_mtime_ns}:{st.st_size}:{h}"


def akteure_zuordnen(con, akteure) -> int:
    """Akteure der Beziehungen nach den aktuellen Aliasen neu bestimmen. Modul 2 führt Akteure zusammen oder trennt
    sie (Reiter „Aliase“); danach zeigen alte IDs ins Leere. Gibt die Zahl geänderter Beziehungen zurück."""
    idx = bez.akteur_index(akteure)
    n = 0
    entschieden = {(r["dok"], r["schluessel"]) for r in con.execute("SELECT dok, schluessel FROM bez_entscheidungen")}
    with con:
        for r in con.execute("SELECT id, dok, schluessel, subjekt, objekt, subjekt_akteur, objekt_akteur, relation, "
                             "quelle, status, grund FROM beziehungen").fetchall():
            s, o = bez.akteur_von(r["subjekt"], idx), bez.akteur_von(r["objekt"], idx)
            status, grund = r["status"], r["grund"]
            if (r["dok"], r["schluessel"]) not in entschieden:  # Stammdaten können sich geändert haben
                konflikt = bez.stamm_konflikt({"relation": r["relation"], "subjekt_akteur": s, "objekt_akteur": o},
                                              akteure)
                if konflikt and status == "belegt":
                    status, grund = "pruefen", bez.KONFLIKT
                elif not konflikt and grund == bez.KONFLIKT and r["quelle"]:
                    status, grund = "belegt", None
            if (s, o, status, grund) != (r["subjekt_akteur"], r["objekt_akteur"], r["status"], r["grund"]):
                con.execute("UPDATE beziehungen SET subjekt_akteur=?, objekt_akteur=?, status=?, grund=? WHERE id=?",
                            (s, o, status, grund, r["id"]))
                n += 1
    return n


def md_aktualisieren(cfg, con=None) -> int:
    """Nach Modul 2: Akteur-Links in `# Beziehungen` an die aktuellen Akteure anpassen (ohne LLM)."""
    con = con or verbinden(cfg.db_pfad)
    akteure = akteure_laden(con)
    akteure_zuordnen(con, akteure)
    return md_alle(cfg, con, _dokumente(con), akteure)


def md_alle(cfg, con, docs, akteure) -> int:
    geaendert = 0
    for d in docs:
        pfad = cfg.ablage / d["md_pfad"]
        st = con.execute("SELECT md_stand FROM bez_stand WHERE dok=?", (d["id"],)).fetchone()
        if not st or not pfad.exists():
            continue
        liste = dok_beziehungen(con, d["id"])
        inhalt = [[(b["subjekt"], b["relation"], b["objekt"], b["beleg"], b["status"], b["subjekt_akteur"],
                    b["objekt_akteur"]) for b in liste],
                  sorted({akteure[a]["name"] for b in liste for a in (b["subjekt_akteur"], b["objekt_akteur"])
                          if a in akteure})]
        if st["md_stand"] == _md_stand(pfad, inhalt):
            continue
        geaendert += md_ergaenzen(cfg, d, liste, akteure)
        with con:
            con.execute("UPDATE bez_stand SET md_stand=? WHERE dok=?", (_md_stand(pfad, inhalt), d["id"]))
    return geaendert


# ---------- Lauf ----------

def lauf(cfg, limit=None, phasen=("chunks", "beziehungen"), log=print) -> dict:
    """Modul 3a für alle abgelegten Dokumente (oder die ersten `limit` nach ID, als feste Stichprobe).
    Nur Anzahlen in der Ausgabe, keine Inhalte oder Dateinamen."""
    c = einstellungen(cfg)
    with sperre(cfg):
        return _lauf(cfg, c, limit, phasen, log)


def _lauf(cfg, c, limit, phasen, log) -> dict:
    con = verbinden(cfg.db_pfad)
    alle = _dokumente(con)
    docs = alle[:limit] if limit else alle
    z = {"dokumente": len(docs)}
    if not limit:  # gelöschte oder nicht mehr abgelegte Dokumente aus dem Index nehmen
        ids = {d["id"] for d in alle}
        weg = {r[0] for r in con.execute("SELECT dok FROM chunk_stand UNION SELECT dok FROM bez_stand")} - ids
        for doc_id in weg:
            entfernen(con, doc_id)
        z["entfernt"] = len(weg)
    t0 = time.time()

    if "chunks" in phasen:
        emb = Embeddings(c, con)
        packer = ch.Packer(c["ziel_tokens"], c["max_tokens"], c["min_tokens"], c["zeichen_je_token"])
        zc = {"neu": 0, "unveraendert": 0, "ohne_text": 0, "fehler": 0}
        ausfaelle = 0
        for i, d in enumerate(docs, 1):
            try:
                zc[chunks_dokument(cfg, con, c, d, emb, packer)] += 1
                ausfaelle = 0
            except llm.NichtErreichbar as e:
                ausfaelle += 1
                zc["fehler"] += 1
                if ausfaelle >= MAX_AUSFAELLE:
                    z["abbruch"] = f"Embedding-Server nicht erreichbar ({type(e).__name__})"
                    log(f"Abbruch: {z['abbruch']}")
                    break
            except Exception as e:
                zc["fehler"] += 1
                log(f"  [{i}/{len(docs)}] Chunks: Fehler {type(e).__name__}")
                _fehler_log(cfg, d["id"], "chunks")
            if i % 50 == 0 or i == len(docs):
                log(f"  Chunks [{i}/{len(docs)}] {zc}, Embeddings neu {emb.berechnet}, aus Cache {emb.aus_cache}, "
                    f"{round(time.time() - t0)} s")
        z.update({f"chunks_{k}": v for k, v in zc.items()}, embeddings_neu=emb.berechnet,
                 embeddings_cache=emb.aus_cache)
        z["chunks_gesamt"] = con.execute("SELECT count(*) FROM chunks").fetchone()[0]

    if "beziehungen" in phasen and "abbruch" not in z:
        modell = llm.Llm(c)
        akteure = akteure_laden(con)
        idx = bez.akteur_index(akteure)
        zb = {"neu": 0, "unveraendert": 0, "ohne_text": 0, "fehler": 0, "aufgegeben": 0}
        ausfaelle, t1 = 0, time.time()
        for i, d in enumerate(docs, 1):
            try:
                zb[beziehungen_dokument(cfg, con, c, d, modell, idx, akteure)] += 1
                ausfaelle = 0
            except llm.NichtErreichbar as e:
                ausfaelle += 1
                zb["fehler"] += 1
                if ausfaelle >= MAX_AUSFAELLE:
                    z["abbruch"] = f"LLM-Server nicht erreichbar ({type(e).__name__})"
                    log(f"Abbruch: {z['abbruch']}")
                    break
            except Exception as e:
                zb["fehler"] += 1
                log(f"  [{i}/{len(docs)}] Beziehungen: Fehler {type(e).__name__}")
                _fehler_log(cfg, d["id"], "beziehungen")
            if i % 10 == 0 or i == len(docs):
                log(f"  Beziehungen [{i}/{len(docs)}] {zb}, {round(time.time() - t1)} s")
        z.update({f"bez_dok_{k}": v for k, v in zb.items()})
        ids = [d["id"] for d in docs]
        frage = ",".join("?" * len(ids))
        for status, n in con.execute(f"SELECT status, count(*) FROM beziehungen WHERE dok IN ({frage}) "
                                     "GROUP BY status", ids):
            z[f"bez_{status}"] = n
        z["bez_dok_gekuerzt"] = con.execute(f"SELECT count(*) FROM bez_stand WHERE gekuerzt=1 AND dok IN ({frage})",
                                            ids).fetchone()[0]
        akteure = akteure_laden(con)  # Modul 2 kann während des Laufs Akteure geändert haben
        z["akteure_neu_zugeordnet"] = akteure_zuordnen(con, akteure)
        z["md_geaendert"] = md_alle(cfg, con, docs, akteure)
        z["okf_probleme"] = len(okf.pruefen(cfg.ablage))
    z["sekunden"] = round(time.time() - t0)
    (cfg.arbeit / "modul3.log").open("a").write(f"{db.jetzt()} {json.dumps(z, ensure_ascii=False)}\n")
    log(f"Modul 3a: {z}")
    return z


def _fehler_log(cfg, doc_id, phase):
    import traceback
    (cfg.arbeit / "fehler.log").open("a").write(f"{db.jetzt()} Modul 3 {phase} {doc_id}\n{traceback.format_exc()}\n")
