"""Modul 3b: Themen-Wiki nach Karpathy „LLM Wiki“. Liest nur Ergebnisse von Modul 1, 2 und 3a (doku.sqlite,
arbeit/lesung/, Ablage/) und schreibt seine eigenen dazu:

- je Thema und Jahr eine Seite `Ablage/wiki/<Jahr>/<Thema>-<Jahr>.md` (`type: Thema`), je Thema eine Überblicksseite
  `Ablage/wiki/<Thema>.md`, dazu `wiki/index.md` und `wiki/regeln.md` (die Regeldatei, geht in jeden Prompt),
- die Rohfassung jeder Seite (mit Platzhaltern) in `wiki_stand`, Funde für „Prüfen“ in `wiki_pruefen`.

Kernregel: Exakte Werte (Beträge, Daten, Nummern) formuliert nie das LLM. Es setzt Platzhalter auf die Werte aus
Modul 2 (`{{D3.W2}}`), das Programm füllt sie ein (`{{wert:<Dokument-ID 12>#<Nr>}}` in der Rohfassung). Steht im
Text trotzdem ein Wert, den es in den Werten der verlinkten Dokumente nicht gibt, kommt die Aussage nach „Prüfen“.
Jede Aussage braucht mindestens eine Quelle (Dokument), sonst wird sie verworfen.

Das Wiki ist abgeleitet: Es lässt sich jederzeit neu erzeugen (anderes Modell, geänderte Regeln). `# Notizen` jeder
Seite gehört dir und bleibt erhalten. Läuft als Stapel (z. B. nachts auf dem Gaming-PC), wiederaufnehmbar: Nach
jedem Stapel einer Seite wird die Rohfassung gespeichert; ein neuer Lauf macht dort weiter.
"""

import fcntl
import hashlib
import json
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, unquote

import yaml

from . import beziehungen as bez
from . import db, llm, modul2, modul3, werte
from .config import VORLAGEN
from .schreiben import _bestehend, atomar, log as log_schreiben, rel_link

PROMPT_VERSION = 1
WIKI = "wiki"
OHNE = {"Unsortiert"}

STANDARD = {
    "llm_url": "http://127.0.0.1:11434/v1",
    "llm_modell": "doku-qwen3-4b",   # für echte Läufe: starkes Modell auf dem Gaming-PC (config.toml [wiki])
    "llm_max_tokens": 6000,
    "llm_timeout": 3600,
    "zeichen_je_dok": 3000,          # so viel Text je neuem Dokument geht in den Prompt
    "zeichen_je_stapel": 40000,      # Obergrenze Dokumenttext je LLM-Aufruf (ohne bisherige Seite)
    "dok_je_stapel": 12,             # höchstens so viele neue Dokumente je LLM-Aufruf
    "themen": [],                    # leer = alle Themen außer Unsortiert
}

ABSCHNITTE = [("ueberblick", "Überblick"), ("vertraege", "Verträge und Konten"), ("verlauf", "Verlauf"),
              ("offen", "Offen / Fristen"), ("widersprueche", "Widersprüche")]

_AUSSAGE = {"type": "object", "properties": {"text": {"type": "string"},
                                             "quellen": {"type": "array", "items": {"type": "string"}}},
            "required": ["text", "quellen"]}
SCHEMA = {"type": "object", "properties": {k: {"type": "array", "items": _AUSSAGE} for k, _ in ABSCHNITTE},
          "required": [k for k, _ in ABSCHNITTE]}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS wiki_stand (
    seite TEXT PRIMARY KEY,            -- "Thema|Jahr"
    eingabe TEXT,                      -- Hash aus Modell, Prompt-Version, Regeln
    signaturen TEXT,                   -- JSON {dok: Signatur} der schon eingepflegten Dokumente
    roh TEXT,                          -- JSON-Rohfassung mit Platzhaltern auf echte IDs
    status TEXT,                       -- ok | teilweise | fehler
    fehler TEXT, versuche INTEGER DEFAULT 0, sekunden REAL, verworfen INTEGER DEFAULT 0, zeit TEXT
);
CREATE TABLE IF NOT EXISTS wiki_pruefen (
    seite TEXT, schluessel TEXT, abschnitt TEXT, grund TEXT, text TEXT,
    PRIMARY KEY (seite, schluessel, grund)
);
CREATE TABLE IF NOT EXISTS wiki_entscheidungen (
    seite TEXT, schluessel TEXT, entscheidung TEXT, zeit TEXT,   -- ok | entfernen
    PRIMARY KEY (seite, schluessel)
);
"""

PROMPT = """Du pflegst die Wiki-Seite „{titel}“ einer privaten Ablage von Schreiben und E-Mails.

{regeln}

Beteiligte (Platzhalter für Personen und Organisationen):
{akteure}

Bisherige Seite als JSON (leer bei einer neuen Seite):
{alt}

Bereits eingepflegte Dokumente (nur Kopfzeile, die Aussagen dazu stehen in der bisherigen Seite):
{bekannt}

Neue Dokumente, die jetzt einzupflegen sind:
{neu}

Gib die vollständige, fortgeschriebene Seite als JSON gemäß Schema aus. Jeder Abschnitt ist eine Liste von Aussagen mit
`text` und `quellen` (Dokumentkürzel wie "D3"). Werte nur als Platzhalter wie {{{{D3.W2}}}}, Beteiligte als {{{{A1}}}}."""

PLATZHALTER_KURZ = re.compile(r"\{\{\s*(D\d+)\.W(\d+)\s*\}\}|\{\{\s*(A\d+)\s*\}\}")
PLATZHALTER = re.compile(r"\{\{(wert|akteur|unbekannt):([^}]+)\}\}")
ZIFFERN = re.compile(r"(?<![\w])\d(?:[\d .\-/]*\d)?(?![\w])")
MIN_ZIFFERN = 5  # kürzere Ziffernfolgen (Jahreszahlen, Hausnummern) gelten nicht als Nummer


def einstellungen(cfg) -> dict:
    return {**STANDARD, **cfg.daten.get("wiki", {})}


def verbinden(pfad):
    con = modul3.verbinden(pfad)
    con.executescript(SCHEMA_SQL)
    return con


def _sha(*teile) -> str:
    return hashlib.sha256("\x1f".join(str(t) for t in teile).encode()).hexdigest()


@contextmanager
def sperre(cfg):
    cfg.arbeit.mkdir(parents=True, exist_ok=True)
    with open(cfg.arbeit / "wiki.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


# ---------- Daten sammeln ----------

def seiten(cfg, con, c=None) -> dict:
    """{(thema, jahr): [Dokumente nach Datum]} für alle abgelegten Dokumente mit Thema und Jahr."""
    c = c or einstellungen(cfg)
    erlaubt = set(c["themen"]) if c["themen"] else None
    erg = {}
    for d in modul3._dokumente(con):
        f = d["felder"]
        thema, jahr = f.get("thema"), str(f.get("jahr") or "")
        if not thema or thema in OHNE or not jahr.isdigit() or (erlaubt and thema not in erlaubt):
            continue
        erg.setdefault((thema, jahr), []).append(d)
    for liste in erg.values():
        liste.sort(key=lambda d: (d["felder"].get("datum") or "", d["id"]))
    return erg


def seite_schluessel(thema, jahr) -> str:
    return f"{thema}|{jahr}"


def seite_pfad(cfg, thema, jahr) -> Path:
    return cfg.ablage / WIKI / jahr / f"{thema}-{jahr}.md"


def regeln(cfg) -> str:
    """Regeldatei anlegen (aus der Vorlage), falls sie fehlt; zurück kommt der Teil für den Prompt."""
    p = cfg.ablage / WIKI / "regeln.md"
    if not p.exists():
        atomar(p, (VORLAGEN / "wiki-regeln.md").read_text(encoding="utf-8"))
    text = re.sub(r"^---\n.*?\n---\n", "", p.read_text(encoding="utf-8"), flags=re.S)
    i = text.find("## Regeln für das Modell")
    return (text[i:] if i >= 0 else text).strip()


def _lesung(cfg, doc_id):
    return modul3._lesung(cfg, doc_id)


def dok_daten(cfg, con, d, akteure) -> dict:
    """Alles, was das Wiki über ein Dokument wissen darf: Kopf, Werte (Modul 2), Akteure, belegte Beziehungen (3a)."""
    ws = modul2.dok_werte(con, d["id"])
    beteiligte = [(r["rolle"], r["akteur"]) for r in con.execute(
        "SELECT rolle, akteur FROM dok_akteure WHERE dok=? ORDER BY rolle, akteur", (d["id"],)) if r["akteur"] in akteure]
    bz = [b for b in modul3.dok_beziehungen(con, d["id"]) if b["status"] in ("belegt", "bestaetigt")]
    return {"d": d, "werte": ws, "akteure": beteiligte, "beziehungen": bz}


def signatur(cfg, info) -> str:
    """Ändert sich etwas, das in den Prompt eingeht, ändert sich die Signatur, und die Seite wird neu erzeugt."""
    d = info["d"]
    lesung = _lesung(cfg, d["id"])
    text = json.dumps(list(werte.stuecke(lesung)) if lesung else [], ensure_ascii=False)
    return _sha(json.dumps(d["felder"], sort_keys=True, ensure_ascii=False),
                json.dumps([(w["id"], w["art"], w.get("wert"), w.get("waehrung")) for w in info["werte"]]),
                json.dumps(info["akteure"]),
                json.dumps([(b["subjekt_akteur"] or b["subjekt"], b["relation"], b["objekt_akteur"] or b["objekt"])
                            for b in info["beziehungen"]], ensure_ascii=False),
                hashlib.sha256(text.encode()).hexdigest())[:16]


# ---------- Kurz-IDs im Prompt ----------

class Kuerzel:
    """Übersetzt zwischen echten IDs (Dokument, Wert, Akteur) und kurzen Kürzeln im Prompt (D3, D3.W2, A1).
    Lange Hex-IDs schreibt ein LLM leicht falsch ab; kurze Kürzel nicht."""

    def __init__(self, docs: list[dict], akteure: dict):
        self.dok = {f"D{i}": d["id"] for i, d in enumerate(docs, 1)}
        self.dok_kurz = {v: k for k, v in self.dok.items()}
        self.akteure = akteure
        self.akt = {}
        self.akt_kurz = {}

    def akteur(self, aid) -> str:
        if aid not in self.akt_kurz:
            k = f"A{len(self.akt) + 1}"
            self.akt[k], self.akt_kurz[aid] = aid, k
        return self.akt_kurz[aid]

    # echte Rohfassung -> Prompt
    def nach_kurz(self, text: str) -> str:
        def ersetzen(m):
            art, ref = m[1], m[2]
            if art == "wert":
                dok12, nr = ref.split("#")
                for full, k in self.dok_kurz.items():
                    if full.startswith(dok12):
                        return f"{{{{{k}.W{nr}}}}}"
            elif art == "akteur":
                return f"{{{{{self.akteur(ref)}}}}}"
            return m[0]
        return PLATZHALTER.sub(ersetzen, text)

    # Antwort des LLM -> echte Rohfassung
    def nach_echt(self, text: str) -> str:
        def ersetzen(m):
            if m[1]:
                full = self.dok.get(m[1])
                return f"{{{{wert:{full[:12]}#{m[2]}}}}}" if full else f"{{{{unbekannt:{m[1]}.W{m[2]}}}}}"
            aid = self.akt.get(m[3])
            return f"{{{{akteur:{aid}}}}}" if aid else f"{{{{unbekannt:{m[3]}}}}}"
        return PLATZHALTER_KURZ.sub(ersetzen, text)


def _wert_kurz(w) -> str:
    if w.get("wert") is None:
        wert = "unklar"
    elif w.get("waehrung"):
        wert = f"{w['wert']} {w['waehrung']}"
    else:
        wert = w["wert"]
    art = modul2.ART_NAME.get(w["art"], w["art"]) + (f" ({w['typ']})" if w.get("typ") else "")
    return f"{art} = {wert}"


def _kopfzeile(k: Kuerzel, info) -> str:
    d, f = info["d"], info["d"]["felder"]
    teile = [k.dok_kurz[d["id"]], f.get("datum") or "ohne Datum", "E-Mail" if d["typ"] == "mail" else "Brief"]
    von = [k.akteur(a) for r, a in info["akteure"] if r == "absender"]
    teile.append("Absender " + (", ".join(f"{{{{{x}}}}}" for x in von) if von else (f.get("absender") or "unbekannt")))
    if f.get("betreff"):
        teile.append(f"Betreff: {f['betreff']}")
    return " · ".join(teile)


def _dok_block(cfg, k: Kuerzel, info, max_zeichen) -> str:
    d = info["d"]
    kurz = k.dok_kurz[d["id"]]
    zeilen = [f"### {_kopfzeile(k, info)}"]
    for r, a in info["akteure"]:
        k.akteur(a)
    if info["werte"]:
        zeilen.append("Werte (nur als Platzhalter verwenden):")
        zeilen += [f"- {{{{{kurz}.W{w['nr']}}}}}: {_wert_kurz(w)}" for w in info["werte"]]
    if info["beziehungen"]:
        zeilen.append("Belegte Beziehungen:")
        for b in info["beziehungen"]:
            s = f"{{{{{k.akteur(b['subjekt_akteur'])}}}}}" if b["subjekt_akteur"] else b["subjekt"]
            o = f"{{{{{k.akteur(b['objekt_akteur'])}}}}}" if b["objekt_akteur"] else b["objekt"]
            zeilen.append(f"- {s} {bez.RELATION_TEXT.get(b['relation'], b['relation'])} {o}")
    lesung = _lesung(cfg, d["id"])
    text, gekuerzt = bez.eingabetext(list(werte.stuecke(lesung)) if lesung else [], "", max_zeichen)
    zeilen += ["Text" + (" (Anfang)" if gekuerzt else "") + ":", '"""', text.strip(), '"""']
    return "\n".join(zeilen)


def prompt(cfg, c, titel, regeltext, k: Kuerzel, roh_alt, bekannt, neu) -> str:
    alt = {a: [{"text": k.nach_kurz(x["text"]), "quellen": [k.dok_kurz.get(q, q) for q in x["quellen"]]}
               for x in (roh_alt or {}).get(a, [])] for a, _ in ABSCHNITTE} if roh_alt else {}
    neu_txt = "\n\n".join(_dok_block(cfg, k, i, c["zeichen_je_dok"]) for i in neu)
    bekannt_txt = "\n".join(_kopfzeile(k, i) for i in bekannt) or "(keine)"
    akt = "\n".join(f"- {{{{{kz}}}}} = {k.akteure[aid]['name']} ({k.akteure[aid]['art']})"
                    for kz, aid in k.akt.items()) or "(keine)"
    return PROMPT.format(titel=titel, regeln=regeltext, akteure=akt,
                         alt=json.dumps(alt, ensure_ascii=False, indent=1) if alt else "{}",
                         bekannt=bekannt_txt, neu=neu_txt)


def antwort_uebernehmen(antwort: dict, k: Kuerzel) -> tuple[dict, int]:
    """LLM-Antwort -> Rohfassung mit echten IDs. Aussagen ohne gültige Quelle werden verworfen (Regel 1).
    Werte aus einem Dokument, das nicht in den Quellen steht, ziehen dieses Dokument als Quelle nach."""
    roh, verworfen = {}, 0
    for a, _ in ABSCHNITTE:
        liste = []
        for x in antwort.get(a) or []:
            if not isinstance(x, dict) or not str(x.get("text") or "").strip():
                continue
            quellen = [k.dok[q.strip()] for q in x.get("quellen") or [] if isinstance(q, str) and q.strip() in k.dok]
            text = k.nach_echt(" ".join(str(x["text"]).split()))
            for m in PLATZHALTER.finditer(text):
                if m[1] == "wert":
                    full = next((v for v in k.dok.values() if v.startswith(m[2].split("#")[0])), None)
                    if full and full not in quellen:
                        quellen.append(full)
            if not quellen:
                verworfen += 1
                continue
            liste.append({"text": text, "quellen": list(dict.fromkeys(quellen))})
        roh[a] = liste
    return roh, verworfen


# ---------- Stapel ----------

def stapel(cfg, c, infos) -> list[list]:
    """Neue Dokumente in Stapel teilen: höchstens dok_je_stapel Dokumente und zeichen_je_stapel Zeichen."""
    erg, akt, z = [], [], 0
    for i in infos:
        lesung = _lesung(cfg, i["d"]["id"])
        n = min(c["zeichen_je_dok"], sum(len(t) for _, _, t in werte.stuecke(lesung))) if lesung else 0
        if akt and (len(akt) >= c["dok_je_stapel"] or z + n > c["zeichen_je_stapel"]):
            erg.append(akt)
            akt, z = [], 0
        akt.append(i)
        z += n
    if akt:
        erg.append(akt)
    return erg


def plan(cfg, con=None) -> dict:
    """Seitenplan ohne LLM, nur Anzahlen: Seiten je Thema und Jahr, Dokumente, Werte, Stapel (= LLM-Aufrufe)."""
    con = con or verbinden(cfg.db_pfad)
    c = einstellungen(cfg)
    zeilen = []
    for (thema, jahr), docs in sorted(seiten(cfg, con, c).items()):
        infos = [{"d": d} for d in docs]
        zeichen = 0
        for d in docs:
            lesung = _lesung(cfg, d["id"])
            zeichen += min(c["zeichen_je_dok"], sum(len(t) for _, _, t in werte.stuecke(lesung))) if lesung else 0
        n_werte = sum(len(modul2.dok_werte(con, d["id"])) for d in docs)
        zeilen.append({"thema": thema, "jahr": jahr, "dokumente": len(docs), "werte": n_werte,
                       "zeichen": zeichen, "stapel": len(stapel(cfg, c, infos))})
    ohne = sum(1 for d in modul3._dokumente(con)
               if d["felder"].get("thema") in OHNE or not str(d["felder"].get("jahr") or "").isdigit())
    return {"seiten": zeilen, "themen": sorted({z["thema"] for z in zeilen}), "ohne_seite": ohne}


def plan_text(p: dict) -> str:
    """Seitenplan als Markdown-Tabelle (Thema × Jahr), nur Anzahlen."""
    jahre = sorted({z["jahr"] for z in p["seiten"]})
    je = {(z["thema"], z["jahr"]): z for z in p["seiten"]}
    t = ["| Thema | " + " | ".join(jahre) + " | Seiten | Dokumente | LLM-Aufrufe |",
         "|---|" + "---:|" * (len(jahre) + 3)]
    for th in p["themen"]:
        zs = [je.get((th, j)) for j in jahre]
        t.append(f"| {th} | " + " | ".join(str(z["dokumente"]) if z else "" for z in zs)
                 + f" | {sum(1 for z in zs if z)} | {sum(z['dokumente'] for z in zs if z)}"
                 f" | {sum(z['stapel'] for z in zs if z)} |")
    s = p["seiten"]
    t.append("| **Summe** | " + " | ".join(str(sum(z["dokumente"] for z in s if z["jahr"] == j)) for j in jahre)
             + f" | {len(s)} | {sum(z['dokumente'] for z in s)} | {sum(z['stapel'] for z in s)} |")
    t += ["", f"Jahresseiten: {len(s)}, Überblicksseiten: {len(p['themen'])}, "
              f"Dokumente ohne Seite (Unsortiert/ohne Jahr): {p['ohne_seite']}"]
    groesste = sorted(s, key=lambda z: -z["dokumente"])[:5]
    if groesste:
        t.append("Größte Seiten: " + ", ".join(f"{z['thema']} {z['jahr']} ({z['dokumente']} Dok., "
                                               f"{z['stapel']} Aufrufe)" for z in groesste))
    return "\n".join(t)


# ---------- Seite erzeugen ----------

def seite_bauen(cfg, con, c, modell: llm.Llm, thema, jahr, docs, akteure, regeltext, log=print) -> str:
    """Eine Seite auf Stand bringen. Rückgabe: unveraendert | neu | fortgeschrieben | fehler."""
    key = seite_schluessel(thema, jahr)
    eingabe = _sha(PROMPT_VERSION, modell.modell, regeltext, c["zeichen_je_dok"])
    infos = [dok_daten(cfg, con, d, akteure) for d in docs]
    sig = {i["d"]["id"]: signatur(cfg, i) for i in infos}
    alt = con.execute("SELECT * FROM wiki_stand WHERE seite=?", (key,)).fetchone()
    alt_sig = json.loads(alt["signaturen"] or "{}") if alt else {}
    roh = json.loads(alt["roh"]) if alt and alt["roh"] else None
    # Einpflegen nur, wenn sich an den schon eingepflegten Dokumenten nichts geändert hat; sonst neu erzeugen
    fortsetzbar = alt and alt["eingabe"] == eingabe and all(sig.get(d) == s for d, s in alt_sig.items())
    if not fortsetzbar:
        alt_sig, roh = {}, None
    neu = [i for i in infos if i["d"]["id"] not in alt_sig]
    if not neu and alt and alt["status"] == "ok":
        return "unveraendert"
    if fortsetzbar and alt["status"] == "fehler" and alt["versuche"] >= modul3.MAX_VERSUCHE:
        return "fehler"  # gleiche Eingabe scheitert wieder; neu versuchen mit `doku wiki --neu`
    k = Kuerzel(docs, akteure)
    bekannt = [i for i in infos if i["d"]["id"] in alt_sig]
    ergebnis = "fortgeschrieben" if bekannt else "neu"
    verworfen_ges = 0
    t0 = time.time()
    for teil in stapel(cfg, c, neu):
        p = prompt(cfg, c, f"{thema} {jahr}", regeltext, k, roh, bekannt, teil)
        try:
            try:
                antwort, _ = modell.json(p, SCHEMA)
            except (llm.NichtErreichbar, llm.AntwortZuLang):
                raise
            except llm.LlmFehler:
                antwort, _ = modell.json(p, SCHEMA)
        except llm.NichtErreichbar:
            raise
        except llm.LlmFehler as e:
            versuche = (alt["versuche"] if alt and alt["status"] == "fehler" else 0) + 1
            if isinstance(e, llm.AntwortZuLang):
                versuche = modul3.MAX_VERSUCHE
            with con:
                con.execute("INSERT OR REPLACE INTO wiki_stand VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (key, eingabe, json.dumps(alt_sig, sort_keys=True), json.dumps(roh, ensure_ascii=False)
                             if roh else None, "fehler", str(e)[:300], versuche, round(time.time() - t0, 1),
                             verworfen_ges, db.jetzt()))
            log(f"  Wiki {len(bekannt)}+{len(teil)} Dok.: LLM-Antwort unbrauchbar ({type(e).__name__})")
            return "fehler"
        roh, verworfen = antwort_uebernehmen(antwort, k)
        verworfen_ges += verworfen
        bekannt += teil
        alt_sig.update({i["d"]["id"]: sig[i["d"]["id"]] for i in teil})
        fertig = len(bekannt) == len(infos)
        with con:  # Zwischenstand nach jedem Stapel: ein Abbruch verliert höchstens einen Stapel
            con.execute("INSERT OR REPLACE INTO wiki_stand VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (key, eingabe, json.dumps(alt_sig, sort_keys=True), json.dumps(roh, ensure_ascii=False),
                         "ok" if fertig else "teilweise", None, 0, round(time.time() - t0, 1), verworfen_ges,
                         db.jetzt()))
    return ergebnis


# ---------- Einfüllen und Prüfen ----------

def _norm_ziffern(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _wert_anzeige(w) -> str:
    if w.get("wert") is None:
        return "?"
    if w["art"] == "betrag":
        try:
            zahl = f"{float(w['wert']):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        except ValueError:
            zahl = w["wert"]
        return f"{zahl} {w.get('waehrung') or ''}".strip()
    if w["art"] in ("datum", "frist") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", w["wert"]):
        j, m, t = w["wert"].split("-")
        return f"{t}.{m}.{j}"
    return w["wert"]


def freie_werte(text: str, erlaubt: list[dict]) -> list[str]:
    """Beträge, Daten und Nummern, die das LLM selbst in den Text geschrieben hat und die es in den Werten der
    verlinkten Dokumente nicht gibt. `text` ist der Aussagetext ohne Platzhalter."""
    normal = {(w["art"] if w["art"] != "frist" else "datum", str(w.get("wert"))) for w in erlaubt if w.get("wert")}
    ziffern = {_norm_ziffern(w.get("wert")) for w in erlaubt if w.get("wert")} | \
              {_norm_ziffern(w.get("roh")) for w in erlaubt}
    funde, rest = [], text
    for w in werte.aus_text(text):
        art = "datum" if w["art"] == "frist" else w["art"]
        if w["art"] == "frist" and not w.get("wert") and not w.get("optionen"):
            continue  # relative Frist in Worten („innerhalb eines Monats“): kein exakter Wert
        kandidaten = [w.get("wert")] if w.get("wert") else (w.get("optionen") or [])
        if not any((art, str(x)) in normal or _norm_ziffern(str(x)) in ziffern for x in kandidaten):
            funde.append(w["roh"])
        rest = rest.replace(w["roh"], " ")
    for m in ZIFFERN.finditer(rest):
        z = _norm_ziffern(m[0])
        if len(z) >= MIN_ZIFFERN and z not in ziffern:
            funde.append(m[0].strip())
    return funde


def aussage_schluessel(key, abschnitt, text) -> str:
    return _sha(key, abschnitt, bez.norm(text))[:16]


def einfuellen(cfg, con, thema, jahr, roh, akteure, docs_von) -> tuple[dict, list]:
    """Rohfassung -> fertige Aussagen (Markdown) und Funde für „Prüfen“. Entscheidungen aus „Prüfen“ wirken hier:
    `entfernen` lässt die Aussage weg, `ok` unterdrückt ihre Funde."""
    key = seite_schluessel(thema, jahr)
    pfad = seite_pfad(cfg, thema, jahr)
    entsch = {r["schluessel"]: r["entscheidung"] for r in con.execute(
        "SELECT schluessel, entscheidung FROM wiki_entscheidungen WHERE seite=?", (key,))}
    werte_je = {}
    for dok in docs_von:
        for w in modul2.dok_werte(con, dok):
            werte_je[w["id"]] = (dok, w)
    fertig, funde = {}, []
    for a, _ in ABSCHNITTE:
        liste = []
        for x in (roh or {}).get(a, []):
            s = aussage_schluessel(key, a, x["text"])
            if entsch.get(s) == "entfernen":
                continue
            quellen = [q for q in x["quellen"] if q in docs_von]
            if not quellen:
                funde.append((s, a, "Quelle nicht mehr vorhanden", x["text"]))
                continue
            gruende, erlaubt = [], [w for q in quellen for w in modul2.dok_werte(con, q)]

            def ersetzen(m):
                art, ref = m[1], m[2]
                if art == "wert":
                    if ref not in werte_je:
                        gruende.append("Platzhalter auf unbekannten Wert")
                        return "⚠?"
                    dok, w = werte_je[ref]
                    if w.get("wert") is None or w.get("pruefen"):
                        gruende.append("Wert in Modul 2 noch unklar")
                    link = rel_link(pfad.parent, cfg.ablage / docs_von[dok]["md_pfad"])
                    return f"[{_wert_anzeige(w)}]({link})"
                if art == "akteur":
                    if ref not in akteure:
                        gruende.append("Platzhalter auf unbekannten Beteiligten")
                        return "⚠?"
                    link = rel_link(pfad.parent, cfg.ablage / modul3.AKTEURE / (ref + ".md"))
                    return f"[{akteure[ref]['name'].replace(']', ')')}]({link})"
                gruende.append("Platzhalter unbekannt")
                return "⚠?"

            text = PLATZHALTER.sub(ersetzen, x["text"])
            frei = freie_werte(PLATZHALTER.sub(" ", x["text"]), erlaubt)
            if frei:
                gruende.append("Wert im Text ohne Platzhalter: " + ", ".join(frei[:3]))
            if entsch.get(s) == "ok":
                gruende = []
            for g in dict.fromkeys(gruende):
                funde.append((s, a, g, x["text"]))
            liste.append({"text": text, "quellen": quellen, "warn": bool(gruende), "schluessel": s})
        fertig[a] = liste
    return fertig, funde


def _n(n: int, dativ=False) -> str:
    return f"{n} Dokument" if n == 1 else f"{n} Dokument{'en' if dativ else 'e'}"


def _datum(d) -> str:
    v = d["felder"].get("datum")
    return _wert_anzeige({"art": "datum", "wert": v}) if v else "ohne Datum"


def _zeile(cfg, pfad, x, docs_von, mit_datum=False) -> str:
    belege = ", ".join(f"[{_datum(docs_von[q])}]({rel_link(pfad.parent, cfg.ablage / docs_von[q]['md_pfad'])})"
                       for q in x["quellen"])
    vorn = f"**{_datum(docs_von[x['quellen'][0]])}:** " if mit_datum else ""
    return f"* {vorn}{x['text']}{' ⚠' if x['warn'] else ''} ({belege})"


def seite_schreiben(cfg, con, thema, jahr, docs, akteure) -> tuple[bool, int]:
    """Seite aus der Rohfassung schreiben (ohne LLM). (geändert, Anzahl Funde)."""
    key = seite_schluessel(thema, jahr)
    st = con.execute("SELECT * FROM wiki_stand WHERE seite=?", (key,)).fetchone()
    if not st or not st["roh"]:
        return False, 0
    docs_von = {d["id"]: d for d in docs}
    fertig, funde = einfuellen(cfg, con, thema, jahr, json.loads(st["roh"]), akteure, docs_von)
    with con:
        con.execute("DELETE FROM wiki_pruefen WHERE seite=?", (key,))
        con.executemany("INSERT OR IGNORE INTO wiki_pruefen VALUES (?,?,?,?,?)",
                        [(key, s, a, g, t) for s, a, g, t in funde])
    pfad = seite_pfad(cfg, thema, jahr)
    alt_fm, notizen = _bestehend(pfad)
    eingepflegt = [d for d in docs if d["id"] in json.loads(st["signaturen"] or "{}")]
    fm = {"type": "Thema", "title": f"{thema} {jahr}",
          "description": f"Themen-Wiki {thema} {jahr} aus {_n(len(eingepflegt), True)} (abgeleitet, Modul 3b).",
          "tags": ["wiki", "thema"],
          "status": "draft" if funde or st["status"] != "ok" else "stable",
          "sources": [{"id": d["id"][:12], "resource": rel_link(pfad.parent, cfg.ablage / d["md_pfad"])}
                      for d in eingepflegt],
          "x-doku-thema": thema, "x-doku-jahr": jahr,
          "x-doku-wiki": {"dokumente": len(eingepflegt), "offen": len(docs) - len(eingepflegt),
                          "pruefen": len(funde), "stand": st["status"], "verworfen_ohne_quelle": st["verworfen"]}}
    for k, v in alt_fm.items():
        if k not in fm:
            fm[k] = v
    ueber = rel_link(pfad.parent, cfg.ablage / WIKI / (thema + ".md"))
    z = [f"# {thema} {jahr}", "",
         f"*Abgeleitet aus {_n(len(eingepflegt), True)}. Beträge, Daten und Nummern setzt das Programm aus Modul 2 "
         f"ein, jede Aussage verlinkt ihre Quellen. Alle Jahre: [{thema}]({ueber}).*"]
    if len(eingepflegt) < len(docs):
        z.append(f"\n*Noch nicht eingepflegt: {len(docs) - len(eingepflegt)} Dokumente.*")
    for a, titel in ABSCHNITTE:
        liste = fertig.get(a, [])
        if a == "verlauf":
            liste = sorted(liste, key=lambda x: docs_von[x["quellen"][0]]["felder"].get("datum") or "")
        z += ["", f"## {titel}", ""]
        z += [_zeile(cfg, pfad, x, docs_von, a == "verlauf") for x in liste] or ["*(nichts)*"]
    z += ["", "# Notizen", "", notizen, ""]
    text = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000) + "---\n\n" + "\n".join(z)
    if pfad.exists() and pfad.read_text(encoding="utf-8") == text:
        return False, len(funde)
    atomar(pfad, text)
    return True, len(funde)


def ueberblick_schreiben(cfg, con, thema, jahre: dict, akteure) -> bool:
    """Überblicksseite eines Themas über alle Jahre, ohne LLM: Jahresseiten mit ihrem Überblick und dem Offenen."""
    pfad = cfg.ablage / WIKI / f"{thema}.md"
    alt_fm, notizen = _bestehend(pfad)
    fm = {"type": "Thema", "title": thema,
          "description": f"Überblick {thema} über {len(jahre)} Jahr{'' if len(jahre) == 1 else 'e'} (abgeleitet, Modul 3b).",
          "tags": ["wiki", "thema", "ueberblick"], "x-doku-thema": thema}
    for k, v in alt_fm.items():
        if k not in fm:
            fm[k] = v
    z = [f"# {thema}", ""]
    for jahr in sorted(jahre, reverse=True):
        docs = jahre[jahr]
        jp = seite_pfad(cfg, thema, jahr)
        st = con.execute("SELECT roh FROM wiki_stand WHERE seite=?", (seite_schluessel(thema, jahr),)).fetchone()
        if not st or not st["roh"] or not jp.exists():
            z += [f"## {thema} {jahr}", "", f"*{_n(len(docs))}, Seite noch nicht erzeugt*", ""]
            continue
        z += [f"## [{thema} {jahr}]({rel_link(pfad.parent, jp)})", "", f"*{_n(len(docs))}*", ""]
        docs_von = {d["id"]: d for d in docs}
        fertig, _ = einfuellen(cfg, con, thema, jahr, json.loads(st["roh"]), akteure, docs_von)
        # Links der Aussagen sind relativ zur Jahresseite; hier neu relativ zur Überblicksseite
        for a in ("ueberblick", "offen"):
            for x in fertig.get(a, []):
                t = re.sub(r"\]\(([^)]+)\)",
                           lambda m: "](" + rel_link(pfad.parent, jp.parent / unquote(m[1])) + ")", x["text"])
                z.append(f"* {'Offen: ' if a == 'offen' else ''}{t}{' ⚠' if x['warn'] else ''}")
        z.append("")
    z += ["# Notizen", "", notizen, ""]
    text = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000) + "---\n\n" + "\n".join(z)
    if pfad.exists() and pfad.read_text(encoding="utf-8") == text:
        return False
    atomar(pfad, text)
    return True


def index_schreiben(cfg, alle: dict):
    themen = {}
    for (thema, jahr), docs in alle.items():
        themen.setdefault(thema, {})[jahr] = docs
    z = ["# Themen-Wiki", "", "Abgeleitet aus den Dokumenten (Modul 3b). [Regeln](regeln.md)", ""]
    for thema in sorted(themen):
        jahre = [f"[{j}]({quote(j)}/{quote(f'{thema}-{j}.md')})" for j in sorted(themen[thema], reverse=True)
                 if seite_pfad(cfg, thema, j).exists()]
        z.append(f"* [{thema}]({quote(thema)}.md): " + (", ".join(jahre) or "noch keine Jahresseite"))
    p = cfg.ablage / WIKI / "index.md"
    text = "\n".join(z) + "\n"
    if not p.exists() or p.read_text(encoding="utf-8") != text:
        atomar(p, text)


def schreiben_alle(cfg, con, alle=None) -> dict:
    """Alle Wiki-Seiten aus den Rohfassungen neu schreiben (ohne LLM), z. B. nach Korrekturen in Modul 2 oder
    Entscheidungen in „Prüfen“. Werte werden dabei frisch aus Modul 2 eingesetzt."""
    alle = alle if alle is not None else seiten(cfg, con)
    akteure = modul3.akteure_laden(con)
    regeln(cfg)
    z = {"seiten_geschrieben": 0, "pruefen": 0}
    themen = {}
    for (thema, jahr), docs in alle.items():
        geaendert, n = seite_schreiben(cfg, con, thema, jahr, docs, akteure)
        z["seiten_geschrieben"] += geaendert
        z["pruefen"] += n
        themen.setdefault(thema, {})[jahr] = docs
    for thema, jahre in themen.items():
        ueberblick_schreiben(cfg, con, thema, jahre, akteure)
    index_schreiben(cfg, alle)
    return z


def zuruecksetzen(cfg, con, themen=None, jahre=None) -> int:
    """Rohfassungen verwerfen, damit der nächste Lauf die Seiten ganz neu erzeugt (z. B. anderes Modell zum
    Vergleich). Deine Notizen und Entscheidungen in „Prüfen“ bleiben."""
    n = 0
    with con:
        for thema, jahr in seiten(cfg, con):
            if (not themen or thema in themen) and (not jahre or jahr in jahre):
                n += con.execute("DELETE FROM wiki_stand WHERE seite=?", (seite_schluessel(thema, jahr),)).rowcount
    return n


def prompt_ausgeben(cfg, thema, jahr) -> Path | None:
    """Prompt des ersten Stapels einer Seite (neu erzeugt) als Datei unter arbeit/wiki/, ohne LLM. Zum Ansehen
    oder um ihn per Hand an ein anderes Modell zu geben. Enthält Dokumenttext: bleibt auf dem Rechner."""
    con = verbinden(cfg.db_pfad)
    c = einstellungen(cfg)
    docs = seiten(cfg, con, c).get((thema, jahr))
    if not docs:
        return None
    akteure = modul3.akteure_laden(con)
    infos = [dok_daten(cfg, con, d, akteure) for d in docs]
    k = Kuerzel(docs, akteure)
    p = prompt(cfg, c, f"{thema} {jahr}", regeln(cfg), k, None, [], stapel(cfg, c, infos)[0])
    ziel = cfg.arbeit / "wiki" / f"prompt-{thema}-{jahr}.txt"
    atomar(ziel, p + "\n\n--- Schema ---\n" + json.dumps(SCHEMA, ensure_ascii=False, indent=1) + "\n")
    return ziel


# ---------- Prüfen ----------

def entscheiden(con, key, schluessel, entscheidung):
    """entscheidung: ok | entfernen | None (zurücknehmen)."""
    with con:
        if entscheidung:
            con.execute("INSERT OR REPLACE INTO wiki_entscheidungen VALUES (?,?,?,?)",
                        (key, schluessel, entscheidung, db.jetzt()))
        else:
            con.execute("DELETE FROM wiki_entscheidungen WHERE seite=? AND schluessel=?", (key, schluessel))


def pruefen_liste(con) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM wiki_pruefen ORDER BY seite, abschnitt, schluessel")]


def status(cfg, con) -> list[dict]:
    """Je Seite: Thema, Jahr, Dokumente, eingepflegt, Stand, Prüfen (nur Anzahlen) für die Weboberfläche."""
    pr = {r[0]: r[1] for r in con.execute("SELECT seite, count(DISTINCT schluessel) FROM wiki_pruefen GROUP BY seite")}
    erg = []
    for (thema, jahr), docs in sorted(seiten(cfg, con).items()):
        key = seite_schluessel(thema, jahr)
        st = con.execute("SELECT status, signaturen, zeit, fehler FROM wiki_stand WHERE seite=?", (key,)).fetchone()
        erg.append({"seite": key, "thema": thema, "jahr": jahr, "dokumente": len(docs),
                    "eingepflegt": len(json.loads(st["signaturen"] or "{}")) if st else 0,
                    "stand": st["status"] if st else "–", "zeit": st["zeit"] if st else None,
                    "pruefen": pr.get(key, 0),
                    "md": (cfg.ablage / WIKI / jahr / f"{thema}-{jahr}.md").relative_to(cfg.ablage).as_posix()})
    return erg


# ---------- Lauf ----------

def lauf(cfg, themen=None, jahre=None, limit=None, log=print) -> dict:
    """Wiki-Seiten erzeugen oder fortschreiben (Stapel, z. B. nachts). `themen`/`jahre` grenzen ein,
    `limit` = höchstens so viele Seiten mit LLM-Arbeit. Ausgabe nur Anzahlen."""
    c = einstellungen(cfg)
    with sperre(cfg):
        return _lauf(cfg, c, themen, jahre, limit, log)


def _lauf(cfg, c, themen, jahre, limit, log) -> dict:
    con = verbinden(cfg.db_pfad)
    alle = seiten(cfg, con, c)
    auswahl = {k: v for k, v in alle.items() if (not themen or k[0] in themen) and (not jahre or k[1] in jahre)}
    modell = llm.Llm(c)
    akteure = modul3.akteure_laden(con)
    regeltext = regeln(cfg)
    z = {"seiten": len(auswahl), "neu": 0, "fortgeschrieben": 0, "unveraendert": 0, "fehler": 0}
    t0, arbeit, ausfaelle, protokoll = time.time(), 0, 0, []
    for i, ((thema, jahr), docs) in enumerate(sorted(auswahl.items()), 1):
        if limit and arbeit >= limit:
            break
        try:
            r = seite_bauen(cfg, con, c, modell, thema, jahr, docs, akteure, regeltext, log)
            ausfaelle = 0
        except llm.NichtErreichbar as e:
            ausfaelle += 1
            z["fehler"] += 1
            if ausfaelle >= modul3.MAX_AUSFAELLE:
                z["abbruch"] = f"LLM-Server nicht erreichbar ({type(e).__name__})"
                log(f"Abbruch: {z['abbruch']}")
                break
            continue
        z[r] += 1
        if r != "unveraendert":
            arbeit += 1
            if r in ("neu", "fortgeschrieben"):
                protokoll.append(f"**Wiki**: [{thema} {jahr}]({WIKI}/{quote(jahr)}/{quote(f'{thema}-{jahr}.md')}) "
                                 f"{r} ({len(docs)} Dokumente)")
        log(f"  Wiki [{i}/{len(auswahl)}] {r}, {round(time.time() - t0)} s")
    z.update(schreiben_alle(cfg, con, alle))
    from .lauf import indizes_neu
    indizes_neu(cfg, con)  # Link auf das Wiki in Ablage/index.md
    if protokoll:
        log_schreiben(cfg, protokoll)
    z["sekunden"] = round(time.time() - t0)
    (cfg.arbeit / "wiki.log").open("a").write(f"{db.jetzt()} {json.dumps(z, ensure_ascii=False)}\n")
    log(f"Modul 3b: {z}")
    return z

