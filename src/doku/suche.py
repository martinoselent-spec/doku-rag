"""Modul 3a: Hybridsuche über die Chunks. Vektor (Kosinus, numpy) und Volltext (SQLite FTS5, BM25)
werden per Reciprocal Rank Fusion (RRF) zusammengeführt. Übernommen aus dem alten `suche.py`, ohne sqlite-vec:
bei einigen tausend Chunks reicht eine Matrix im Speicher.

Treffer sind Dokumente (bester Chunk je Dokument). Dubletten (gleiches Datum, fast gleicher Text, gleiche Beträge und
Kennungen, etwa dieselbe Mail zweimal oder ein Brief zweimal gescannt) werden zu einem Treffer zusammengefasst.
Fragen nach „letzte/neueste“ oder „älteste“ ordnen die besten Treffer nach Datum.

Absender: Nennt die Frage einen Absender („neuestes Schreiben der HUK“), stehen dessen Dokumente vorn. Erkannt wird
über die Akteure aus Modul 2 (Name, Schreibweisen, Schlüssel), also auch über zusammengeführte Schreibweisen.
Bleibt außer Absender und Zeitbezug nichts Inhaltliches übrig, werden alle Dokumente des Absenders nach Datum
geordnet. Dokumente anderer Absender folgen danach, gehen also nicht verloren. Zählen nur Dokumente des Akteurs, in denen
das erkannte Wort auch steht (Modul 2 fasst manchmal zu viel zusammen), solange es solche gibt.

Nennt die Frage Monat und Jahr („im November 2026“), stehen gut passende Dokumente aus diesem Monat vorn. Zitierte
ältere Mails in einer Antwort (Chunk-Art „zitat“) zählen etwas weniger als der eigene Text."""

import json
import re
import unicodedata
from datetime import date

import numpy as np

from . import aliase, llm
from .chunks import ohne_bausteine

STOPP = set("""der die das den dem des ein eine einer eines einem einen und oder aber ist sind war waren wird werden wurde
wurden hat haben hatte mit von vom zu zum zur im in am an auf aus bei bis für fur über unter nach vor wie was wer wann wo
welche welcher welches welchen ich mich mir mein meine meinem meinen du sie er es wir ihr ihre ihren ihrem sich nicht
noch auch nur so dass da als um alles alle jede jeder""".split())


NEU = {"letzte", "letzten", "letzter", "letztes", "neueste", "neuesten", "neuester", "neuestes", "aktuellste",
       "aktuellsten", "aktuellster", "jüngste", "jüngsten", "jüngster", "zuletzt"}
ALT = {"älteste", "ältesten", "ältester", "ältestes", "früheste", "frühesten", "frühester", "erste", "ersten", "erster",
       "erstes"}


# Wörter, die in einer Frage nichts Inhaltliches sagen, wenn der Absender schon feststeht
ALLGEMEIN = set("""schreiben brief briefe post mail mails email e nachricht nachrichten dokument dokumente
unterlagen sendung sendungen bekommen erhalten geschickt geschrieben kam kamen gekommen zeige zeig finde
gib liste""".split())
MAX_AKTEURE_JE_WORT = 8  # ein Wort, das bei mehr Absendern vorkommt, erkennt allein keinen Absender
ANTEIL_NAME = 0.2  # so viele der Dokumente mit dem Wort müssen vom Absender sein (sonst Allerweltswort)
ORG_ALLGEMEIN = set("""amt kasse bank versicherung versicherungen verwaltung verband verein zentrum klinik praxis
schule gericht stadt gemeinde kreis werke service gesellschaft institut stiftung agentur kanzlei apotheke
krankenhaus post energie immobilien club online shop group gruppe stadtwerke steuerberater hausverwaltung
finanz finanzen deutsche deutschland""".split())
MONATE = {m: i + 1 for i, m in enumerate(("januar", "februar", "maerz", "april", "mai", "juni", "juli", "august",
                                          "september", "oktober", "november", "dezember"))}
MONATE |= {"jan": 1, "feb": 2, "mrz": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "okt": 10,
           "nov": 11, "dez": 12, "jaenner": 1}
ORG_ENDUNG = ("versicherung", "versicherungen", "kasse", "bank", "amt", "gesellschaft", "verwaltung", "werke")


def _woerter(s: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", aliase._ascii(s or "")) if t]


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


def zeitraum(frage: str) -> str | None:
    """'JJJJ-MM', wenn die Frage einen Monat mit Jahr nennt („im November 2026“, „11/2026“, „11.2026“), sonst None.
    Ein Jahr allein zählt nicht: „Steuerbescheid 2024“ meint meist das Steuerjahr, nicht das Datum des Briefs."""
    w = _woerter(frage)
    for a, b in zip(w, w[1:]):
        if a in MONATE and re.fullmatch(r"(19|20)\d\d", b):
            return f"{b}-{MONATE[a]:02d}"
    m = re.search(r"(?<![\d.,/])(0?[1-9]|1[0-2])[./](20\d\d)(?![\d.,/])", frage)
    return f"{m[2]}-{int(m[1]):02d}" if m else None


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


class Absender:
    """Wort -> Akteure, die als Absender mindestens eines Dokuments vorkommen (aus Modul 2)."""

    def __init__(self, con):
        self.con = con
        self.namen, self.woerter, self.doks = {}, {}, {}
        try:
            rows = con.execute("SELECT a.id, a.name, a.aliase, a.schluessel, da.dok FROM akteure a "
                               "JOIN dok_akteure da ON da.akteur=a.id AND da.rolle='absender'").fetchall()
        except Exception:  # Modul 2 noch nicht gelaufen
            rows = []
        for aid, name, al, schl, dok in rows:
            self.doks.setdefault(aid, set()).add(dok)
            if aid in self.namen:
                continue
            self.namen[aid] = name
            texte = [name] + json.loads(al or "[]") + json.loads(schl or "[]")
            for t in {w for x in texte for w in _woerter(x)}:
                self.woerter.setdefault(t, set()).add(aid)
        self.weg = ALLGEMEIN | aliase.GENERISCH | aliase.RECHTSFORM | {aliase._ascii(w) for w in STOPP | NEU | ALT}

    def _ausloeser(self, t: str, gross: bool) -> bool:
        """Kann dieses Wort allein einen Absender erkennen? Nicht bei allgemeinen Wörtern („Versicherung“,
        „Bank“, „Amt“) und nicht bei Wörtern, die viele Absender teilen."""
        if t in self.weg or t in ORG_ALLGEMEIN or (len(t) < 3 and not gross) or t.isdigit():
            return False
        if len(t) > 12 and t.endswith(ORG_ENDUNG):  # „Krankenversicherung“, „Bausparkasse“
            return False
        if len(self.woerter.get(t, ())) > MAX_AKTEURE_JE_WORT:
            return False
        if self.con is None:
            return True
        # Ein Name, kein Allerweltswort: ein guter Teil der Dokumente mit diesem Wort stammt von diesen Absendern
        mit = {r[0] for r in self.con.execute(
            "SELECT DISTINCT c.dok FROM chunks_fts f JOIN chunks c ON c.id=f.rowid WHERE chunks_fts MATCH ?",
            ('"' + t + '"',))}
        von = set().union(*(self.doks[a] for a in self.woerter[t]))
        return not mit or len(mit & von) >= ANTEIL_NAME * len(mit)

    def dokumente(self, ids: list[str], woerter: set[str], ohne_absender: bool = False) -> set[str]:
        """Dokumente der Akteure, in denen eines der erkannten Wörter steht (Text, Kopf oder Absender-Feld); steht es
        in keinem, alle. Schützt vor Akteuren, die Modul 2 mit fremden Schreibweisen zusammengeführt hat.
        ohne_absender: dazu Dokumente ganz ohne erkannten Absender, in denen das Wort steht (Briefkopf nicht gelesen);
        nur für Fragen mit Zeitbezug, sonst verdrängen bloße Erwähnungen die echten Schreiben."""
        alle = set().union(*(self.doks[a] for a in ids)) if ids else set()
        if not alle or not woerter or self.con is None:
            return alle
        ohne = set() if not ohne_absender else {r[0] for r in self.con.execute(
            "SELECT DISTINCT c.dok FROM chunks_fts f JOIN chunks c ON c.id=f.rowid WHERE chunks_fts MATCH ? AND "
            "c.dok NOT IN (SELECT dok FROM dok_akteure WHERE rolle='absender')",
            (" OR ".join('"' + w + '"' for w in sorted(woerter)),))}
        alle |= ohne
        mit, ph = set(), ",".join("?" * len(alle))
        for d, text in self.con.execute(f"SELECT dok, coalesce(kopf,'') || ' ' || text FROM chunks WHERE dok IN ({ph}) "
                                        f"UNION ALL SELECT id, felder FROM dokumente WHERE id IN ({ph})",
                                        [*alle, *alle]):
            if d not in mit and woerter & set(_woerter(text)):
                mit.add(d)
        return mit or alle

    def erkennen(self, frage: str, ausdruecklich: bool = False) -> tuple[list[str], set[str]]:
        """(Akteur-IDs, Wörter der Frage, die zum Absender gehören). ausdruecklich: Text aus dem Feld „Absender“,
        dort genügt jedes passende Wort."""
        gross = {aliase._ascii(w) for w in re.findall(r"\b[A-ZÄÖÜ]{2,}\b", unicodedata.normalize("NFKC", frage))}
        q = [t for t in dict.fromkeys(_woerter(frage)) if t not in self.weg and t in self.woerter]
        treffer: dict[str, set[str]] = {}
        for t in q:
            for aid in self.woerter[t]:
                treffer.setdefault(aid, set()).add(t)
        kand = {aid: ts for aid, ts in treffer.items()
                if ausdruecklich or any(self._ausloeser(t, t in gross) for t in ts)}
        if not kand:
            return [], set()
        best = max(len(ts) for ts in kand.values())
        ids = sorted(aid for aid, ts in kand.items() if len(ts) == best)
        return ids, set().union(*(kand[a] for a in ids))


class Suche:
    def __init__(self, cfg, con):
        self.c = modul3_cfg(cfg)
        self.con = con
        self.einbetter = llm.Einbetter(self.c)
        self.k = self.c.get("kandidaten", 50)
        self.rrf_k = self.c.get("rrf_k", 60)
        self.zitat = self.c.get("zitat_gewicht", 0.8)

    def _frage_vektor(self, frage: str):
        if getattr(self, "_fv", (None,))[0] != frage:
            v = np.array(self.einbetter.vektoren([unicodedata.normalize("NFKC", frage)])[0], dtype=np.float32)
            self._fv = (frage, v / (np.linalg.norm(v) or 1))
        return self._fv[1]

    def vektor(self, frage: str, k: int, nur: set[int] | None = None) -> list[int]:
        _matrix.laden(self.con, self.einbetter.modell, self.einbetter.dim)
        if not len(_matrix.ids):
            return []
        werte = _matrix.m @ self._frage_vektor(frage)
        if nur is not None:
            werte = np.where(np.isin(_matrix.ids, np.fromiter(nur, dtype=np.int64, count=len(nur))), werte, -np.inf)
        top = [i for i in np.argsort(-werte)[:k] if werte[i] > -np.inf]
        return [int(_matrix.ids[i]) for i in top]

    def bm25(self, frage: str, k: int, nur: set[int] | None = None) -> list[int]:
        q = fts_anfrage(frage)
        if not q:
            return []
        if nur is None:
            return [r[0] for r in self.con.execute(
                "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts, 0.5, 1.0) LIMIT ?",
                (q, k))]
        if not nur:
            return []
        ids = list(nur)
        return [r[0] for r in self.con.execute(
            f"SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? AND rowid IN ({','.join('?' * len(ids))}) "
            "ORDER BY bm25(chunks_fts, 0.5, 1.0) LIMIT ?", (q, *ids, k))]

    @staticmethod
    def _inhalt(frage: str, abs_woerter: set[str]) -> bool:
        """Bleibt nach Absender, Zeitbezug und allgemeinen Wörtern noch etwas Inhaltliches übrig?"""
        weg = abs_woerter | ALLGEMEIN | {aliase._ascii(w) for w in STOPP | NEU | ALT}
        return any(t not in weg and len(t) > 1 for t in _woerter(frage))

    def hybrid(self, frage: str, nur: set[int] | None = None) -> list[tuple[int, float]]:
        """nur: Suche auf diese Chunks beschränken (Absender-Filter)."""
        punkte: dict[int, float] = {}
        quellen = (self.vektor(frage, self.k), self.bm25(frage, self.k)) if nur is None else \
            (self.vektor(frage, self.k, nur), self.bm25(frage, self.k, nur))
        for liste in quellen:
            for rang, cid in enumerate(liste):
                punkte[cid] = punkte.get(cid, 0) + 1 / (self.rrf_k + rang + 1)
        if punkte and self.zitat != 1:  # zitierte ältere Mail: gehört eigentlich zu einem anderen Dokument
            for (cid,) in self.con.execute(f"SELECT id FROM chunks WHERE art='zitat' AND id IN "
                                           f"({','.join('?' * len(punkte))})", list(punkte)):
                punkte[cid] *= self.zitat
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

    def _absender_chunks(self, doks: set[str]) -> set[int]:
        if not doks:
            return set()
        return {r[0] for r in self.con.execute(
            f"SELECT id FROM chunks WHERE dok IN ({','.join('?' * len(doks))})", list(doks))}

    def suchen(self, frage: str, top: int | None = None, absender: str | None = None) -> list[dict]:
        """absender: Text aus dem Feld „Absender“; sonst wird ein Absender in der Frage gesucht. Das Ergebnis der
        Erkennung steht danach in self.absender (Namen) und self.absender_woerter."""
        if not frage or not fts_anfrage(frage):
            raise LeereAnfrage("Leere Anfrage: bitte einen Suchbegriff angeben")
        top = top or self.c.get("top", 10)
        bester: dict[str, tuple[int, float]] = {}  # Dokument -> bester Chunk, in Rangfolge
        abs_ = Absender(self.con)
        ids, abs_woerter = abs_.erkennen(absender, True) if absender and absender.strip() else abs_.erkennen(frage)
        self.absender = [abs_.namen[a] for a in ids]
        self.absender_woerter = abs_woerter
        richtung = zeitbezug(frage)
        abs_doks = abs_.dokumente(ids, abs_woerter, ohne_absender=bool(richtung))
        liste = self.hybrid(frage)
        if abs_doks:  # die Dokumente des Absenders zuerst: eigene Suche nur über deren Chunks
            erlaubt = self._absender_chunks(abs_doks)
            eigen = self.hybrid(frage, erlaubt)
            liste = eigen + [(cid, w) for cid, w in liste if cid not in erlaubt]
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
        if abs_doks and richtung and not self._inhalt(frage, abs_woerter):
            # „neuestes Schreiben der HUK“: alle Dokumente des Absenders kommen in Frage, nicht nur die Treffer
            fehlt = [d for d in abs_doks if d not in bester]
            if fehlt:
                for d, cid in self.con.execute(f"SELECT dok, min(id) FROM chunks WHERE dok IN "
                                               f"({','.join('?' * len(fehlt))}) GROUP BY dok", fehlt):
                    bester[d] = (cid, 0.0)
        n_abs = sum(1 for d in bester if d in abs_doks)
        doks = list(bester)[:max(top, self.c.get("zeit_kandidaten", 10)) * 3 + n_abs]
        info = self._info(doks) if doks else {}
        gruppen = gruppieren(doks, info, self.c.get("dubletten_aehnlich", 0.85))
        heute = date.today().isoformat()
        for i in info.values():  # ein Datum in der Zukunft ist ein Lesefehler: zählt beim Ordnen nicht
            if i["datum"] and i["datum"] > heute:
                i["datum"] = None
        monat = zeitraum(frage)
        if monat and gruppen:  # „im November 2026“: gut passende Dokumente aus diesem Monat zuerst
            grenze = bester[gruppen[0][0]][1] * self.c.get("zeit_anteil", 0.6)
            vorn = [g for g in gruppen[:self.c.get("zeit_kandidaten", 10)] if bester[g[0]][1] >= grenze
                    and any((info[x]["datum"] or "").startswith(monat) for x in g)]
            gruppen = vorn + [g for g in gruppen if g not in vorn]
        if richtung and gruppen:
            n = self.c.get("zeit_kandidaten", 10)
            grenze = bester[gruppen[0][0]][1] * self.c.get("zeit_anteil", 0.6)
            vorn = [g for g in gruppen[:n] if bester[g[0]][1] >= grenze]
            if abs_doks:
                vorn = [g for g in gruppen if g[0] in abs_doks]
                if self._inhalt(frage, abs_woerter):  # z. B. „letzte Mahnung der HUK“: nur die passenden
                    vorn = [g for g in vorn[:n] if bester[g[0]][1] >= bester[vorn[0][0]][1] * self.c.get(
                        "zeit_anteil", 0.6)]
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
