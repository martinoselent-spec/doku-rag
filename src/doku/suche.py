"""Modul 3a: Hybridsuche über die Chunks. Vektor (Kosinus, numpy) und Volltext (SQLite FTS5, BM25)
werden per Reciprocal Rank Fusion (RRF) zusammengeführt. Übernommen aus dem alten `suche.py`, ohne sqlite-vec:
bei einigen tausend Chunks reicht eine Matrix im Speicher.

Treffer sind Dokumente (bester Chunk je Dokument). Dubletten (gleiches Datum, fast gleicher Text, gleiche Beträge und
Kennungen, etwa dieselbe Mail zweimal oder ein Brief zweimal gescannt) werden zu einem Treffer zusammengefasst.
Fragen nach „letzte/neueste“ oder „älteste“ ordnen die besten Treffer nach Datum."""

import json
import re
import unicodedata

import numpy as np

from . import llm
from .chunks import ohne_bausteine

STOPP = set("""der die das den dem des ein eine einer eines einem einen und oder aber ist sind war waren wird werden wurde
wurden hat haben hatte mit von vom zu zum zur im in am an auf aus bei bis für fur über unter nach vor wie was wer wann wo
welche welcher welches welchen ich mich mir mein meine meinem meinen du sie er es wir ihr ihre ihren ihrem sich nicht
noch auch nur so dass da als um alles alle jede jeder""".split())


NEU = {"letzte", "letzten", "letzter", "letztes", "neueste", "neuesten", "neuester", "neuestes", "aktuellste",
       "aktuellsten", "aktuellster", "jüngste", "jüngsten", "jüngster", "zuletzt"}
ALT = {"älteste", "ältesten", "ältester", "ältestes", "früheste", "frühesten", "frühester", "erste", "ersten", "erster",
       "erstes"}


class LeereAnfrage(ValueError):
    pass


def zeitbezug(frage: str) -> str | None:
    """'neu', 'alt' oder None je nachdem, ob die Frage nach dem neuesten oder ältesten Dokument fragt."""
    woerter = set(re.findall(r"\w+", unicodedata.normalize("NFKC", frage).lower()))
    if woerter & NEU:
        return "neu"
    if woerter & ALT:
        return "alt"
    return None


def dublette(a: dict, b: dict, schwelle: float) -> bool:
    """a, b: {'datum', 'woerter' (Menge), 'werte' (Menge der Beträge/Kennungen)}."""
    if a["datum"] != b["datum"] or a["werte"] != b["werte"]:
        return False
    return len(a["woerter"] & b["woerter"]) / max(1, len(a["woerter"] | b["woerter"])) >= schwelle


def gruppieren(doks: list[str], info: dict[str, dict], schwelle: float) -> list[list[str]]:
    """Fasst Dubletten zusammen; Reihenfolge der Gruppen und innerhalb bleibt die der Eingabe."""
    gruppen: list[list[str]] = []
    for d in doks:
        for g in gruppen:
            if any(dublette(info[d], info[x], schwelle) for x in g):
                g.append(d)
                break
        else:
            gruppen.append([d])
    return gruppen


def fts_anfrage(frage: str) -> str:
    frage = unicodedata.normalize("NFKC", frage)
    woerter = [w.strip(".,") for w in re.findall(r"[\wÄÖÜäöüß][\w.,/-]*[\wÄÖÜäöüß]|\w", frage)
               if w.lower() not in STOPP]
    return " OR ".join(dict.fromkeys('"' + w.replace('"', "") + '"' for w in woerter if len(w) >= 2))


class Matrix:
    """Alle Chunk-Vektoren eines Modells als normierte Matrix; neu geladen, wenn sich der Index ändert."""

    def __init__(self):
        self.stand, self.ids, self.m = None, np.zeros(0, dtype=np.int64), None

    def laden(self, con, modell: str, dim: int):
        stand = con.execute("SELECT count(*), coalesce(max(id),0), coalesce(sum(id),0) FROM chunks").fetchone()
        stand = (tuple(stand), modell)
        if stand == self.stand:
            return
        rows = con.execute("SELECT c.id, e.vektor FROM chunks c JOIN embeddings e ON e.hash=c.embed_hash "
                           "WHERE e.modell=?", (modell,)).fetchall()
        self.ids = np.array([r[0] for r in rows], dtype=np.int64)
        m = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), dim) \
            if rows else np.zeros((0, dim), dtype=np.float32)
        norm = np.linalg.norm(m, axis=1, keepdims=True)
        self.m = m / np.where(norm == 0, 1, norm)
        self.stand = stand


_matrix = Matrix()


class Suche:
    def __init__(self, cfg, con):
        self.c = modul3_cfg(cfg)
        self.con = con
        self.einbetter = llm.Einbetter(self.c)
        self.k = self.c.get("kandidaten", 50)
        self.rrf_k = self.c.get("rrf_k", 60)

    def vektor(self, frage: str, k: int) -> list[int]:
        _matrix.laden(self.con, self.einbetter.modell, self.einbetter.dim)
        if not len(_matrix.ids):
            return []
        v = np.array(self.einbetter.vektoren([unicodedata.normalize("NFKC", frage)])[0], dtype=np.float32)
        v /= np.linalg.norm(v) or 1
        werte = _matrix.m @ v
        top = np.argsort(-werte)[:k]
        return [int(_matrix.ids[i]) for i in top]

    def bm25(self, frage: str, k: int) -> list[int]:
        q = fts_anfrage(frage)
        if not q:
            return []
        return [r[0] for r in self.con.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts, 0.5, 1.0) LIMIT ?", (q, k))]

    def hybrid(self, frage: str) -> list[tuple[int, float]]:
        punkte: dict[int, float] = {}
        for liste in (self.vektor(frage, self.k), self.bm25(frage, self.k)):
            for rang, cid in enumerate(liste):
                punkte[cid] = punkte.get(cid, 0) + 1 / (self.rrf_k + rang + 1)
        return sorted(punkte.items(), key=lambda kv: -kv[1])

    def _info(self, doks: list[str]) -> dict[str, dict]:
        frage = ",".join("?" * len(doks))
        info = {d: {"datum": None, "woerter": set(), "werte": frozenset()} for d in doks}
        for d, felder in self.con.execute(f"SELECT id, felder FROM dokumente WHERE id IN ({frage})", doks):
            info[d]["datum"] = json.loads(felder or "{}").get("datum")
        for d, text in self.con.execute(f"SELECT dok, text FROM chunks WHERE dok IN ({frage})", doks):
            info[d]["woerter"] |= set(re.findall(r"\w+", text.lower()))
        for d, werte in self.con.execute(f"SELECT id, werte FROM dok_werte WHERE id IN ({frage})", doks):
            info[d]["werte"] = frozenset(str(w.get("wert")) for w in json.loads(werte or "[]")
                                         if w.get("art") in ("betrag", "kennung"))
        return info

    def suchen(self, frage: str, top: int | None = None) -> list[dict]:
        if not frage or not fts_anfrage(frage):
            raise LeereAnfrage("Leere Anfrage: bitte einen Suchbegriff angeben")
        top = top or self.c.get("top", 10)
        bester: dict[str, tuple[int, float]] = {}  # Dokument -> bester Chunk, in Rangfolge
        liste = self.hybrid(frage)
        if liste:
            ids = [cid for cid, _ in liste]
            dok_von, baustein = {}, set()
            for cid, dok, text in self.con.execute(
                    f"SELECT id, dok, text FROM chunks WHERE id IN ({','.join('?' * len(ids))})", ids):
                dok_von[cid] = dok
                if not ohne_bausteine(text).strip():
                    baustein.add(cid)  # nur Vertraulichkeitshinweis o. Ä. (Chunks vor CHUNK_VERSION 2)
            for cid, wert in liste:
                if cid in dok_von and cid not in baustein:
                    bester.setdefault(dok_von[cid], (cid, wert))
        doks = list(bester)[:max(top, self.c.get("zeit_kandidaten", 10)) * 3]
        info = self._info(doks) if doks else {}
        gruppen = gruppieren(doks, info, self.c.get("dubletten_aehnlich", 0.85))
        richtung = zeitbezug(frage)
        if richtung and gruppen:
            n = self.c.get("zeit_kandidaten", 10)
            grenze = bester[gruppen[0][0]][1] * self.c.get("zeit_anteil", 0.6)
            vorn = [g for g in gruppen[:n] if bester[g[0]][1] >= grenze]
            rest = [g for g in gruppen if g not in vorn]
            mit = sorted((g for g in vorn if info[g[0]]["datum"]), key=lambda g: info[g[0]]["datum"],
                         reverse=richtung == "neu")
            gruppen = mit + [g for g in vorn if not info[g[0]]["datum"]] + rest
        erg = []
        for g in gruppen[:top]:
            cid, wert = bester[g[0]]
            r = self.con.execute("SELECT c.id, c.dok, c.nr, c.quelle, c.seite_von, c.seite_bis, c.art, c.text, "
                                 "d.felder, d.md_pfad FROM chunks c JOIN dokumente d ON d.id=c.dok WHERE c.id=?",
                                 (cid,)).fetchone()
            if r:
                weitere = [dict(x) for x in self.con.execute(
                    f"SELECT id, md_pfad FROM dokumente WHERE id IN ({','.join('?' * len(g[1:]))})", g[1:])]
                erg.append({**dict(r), "text": ohne_bausteine(r["text"]) or r["text"], "wert": wert,
                            "dubletten": weitere})
        return erg


def modul3_cfg(cfg) -> dict:
    from .modul3 import einstellungen
    return einstellungen(cfg)
