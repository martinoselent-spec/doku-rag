"""Zustand in einer SQLite-Datei."""

import json
import sqlite3
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS dateien (
    nas_pfad    TEXT PRIMARY KEY,   -- Quellordner/relativer Pfad
    groesse     INTEGER,
    mtime       TEXT,
    sha256      TEXT,
    verschwunden INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS dokumente (
    id          TEXT PRIMARY KEY,   -- SHA-256 des Originals
    nas_pfad    TEXT,               -- erster Fundort
    typ         TEXT,               -- pdf | mail | unbekannt
    status      TEXT,               -- fertig | pruefen | ignoriert | geloescht
    fehler      TEXT,               -- Fehlercodes, kommagetrennt
    pruefen     TEXT,               -- JSON-Liste zu prüfender Felder
    felder      TEXT,               -- JSON: absender, empfaenger, datum, betreff, thema, jahr
    md_pfad     TEXT,               -- relativ zu Ablage/
    version     INTEGER DEFAULT 0,  -- SCHREIB_VERSION des letzten Schreibens
    versuche    INTEGER DEFAULT 0,
    verified_at TEXT,
    dubletten   TEXT DEFAULT '[]',  -- weitere NAS-Pfade mit gleichem Inhalt
    aktualisiert TEXT
);
CREATE TABLE IF NOT EXISTS korrekturen (
    id    TEXT,
    feld  TEXT,                     -- absender, empfaenger, datum, betreff, thema, ocr, ablegen
    wert  TEXT,
    zeit  TEXT,
    PRIMARY KEY (id, feld)
);
CREATE TABLE IF NOT EXISTS laeufe (
    start TEXT, ende TEXT, zahlen TEXT
);
"""


def jetzt() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def verbinden(pfad) -> sqlite3.Connection:
    con = sqlite3.connect(pfad, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def korrekturen(con, doc_id) -> dict:
    return {r["feld"]: r["wert"] for r in con.execute(
        "SELECT feld, wert FROM korrekturen WHERE id=?", (doc_id,))}


def korrektur_setzen(con, doc_id, feld, wert):
    if wert is None or wert == "":
        con.execute("DELETE FROM korrekturen WHERE id=? AND feld=?", (doc_id, feld))
    else:
        con.execute("INSERT OR REPLACE INTO korrekturen VALUES (?,?,?,?)",
                    (doc_id, feld, wert, jetzt()))
    # Dokument beim nächsten Lauf neu schreiben
    con.execute("UPDATE dokumente SET version=0 WHERE id=?", (doc_id,))
    con.commit()


def dok(con, doc_id):
    r = con.execute("SELECT * FROM dokumente WHERE id=?", (doc_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["felder"] = json.loads(d["felder"] or "{}")
    d["pruefen"] = json.loads(d["pruefen"] or "[]")
    d["dubletten"] = json.loads(d["dubletten"] or "[]")
    return d
