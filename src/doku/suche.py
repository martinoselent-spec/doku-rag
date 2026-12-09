"""Modul 3a: Hybridsuche über die Chunks. Vektor (Kosinus, numpy) und Volltext (SQLite FTS5, BM25)
werden per Reciprocal Rank Fusion (RRF) zusammengeführt. Übernommen aus dem alten `suche.py`, ohne sqlite-vec:
bei einigen tausend Chunks reicht eine Matrix im Speicher."""

import re
import unicodedata

import numpy as np

from . import llm

STOPP = set("""der die das den dem des ein eine einer eines einem einen und oder aber ist sind war waren wird werden wurde
wurden hat haben hatte mit von vom zu zum zur im in am an auf aus bei bis für fur über unter nach vor wie was wer wann wo
welche welcher welches welchen ich mich mir mein meine meinem meinen du sie er es wir ihr ihre ihren ihrem sich nicht
noch auch nur so dass da als um alles alle jede jeder""".split())


class LeereAnfrage(ValueError):
    pass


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

    def suchen(self, frage: str, top: int | None = None) -> list[dict]:
        if not frage or not fts_anfrage(frage):
            raise LeereAnfrage("Leere Anfrage: bitte einen Suchbegriff angeben")
        top = top or self.c.get("top", 10)
        erg = []
        for cid, wert in self.hybrid(frage)[:top]:
            r = self.con.execute("SELECT c.id, c.dok, c.nr, c.quelle, c.seite_von, c.seite_bis, c.art, c.text, "
                                 "d.felder, d.md_pfad FROM chunks c JOIN dokumente d ON d.id=c.dok WHERE c.id=?",
                                 (cid,)).fetchone()
            if r:
                erg.append({**dict(r), "wert": wert})
        return erg


def modul3_cfg(cfg) -> dict:
    from .modul3 import einstellungen
    return einstellungen(cfg)
