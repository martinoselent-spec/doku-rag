"""Ein Lauf: spiegeln -> erkennen -> lesen -> felder -> sortieren -> schreiben.

Jede Stufe ist wiederholbar. Ein zweiter Lauf ohne Änderungen tut nichts:
- gespiegelt wird nur, was nach Größe/Änderungszeit neu ist,
- gelesen (OCR) wird nur, wenn kein passender Cache in arbeit/lesung/ liegt,
- geschrieben wird nur, wenn sich SCHREIB_VERSION oder eine Korrektur geändert hat.
Ein kaputtes Dokument hält den Lauf nie auf; nach 3 Fehlversuchen bleibt es in „Prüfen“.
"""

import fnmatch
import hashlib
import json
import re
import shutil
import traceback
import unicodedata
from datetime import date
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from . import LESE_VERSION, LESE_VERSION_MAIL, SCHREIB_VERSION, db, felder, mail, modul2, modul3, nas, okf, pdf, schreiben

OHNE_MD = {"unsupported", "empty", "corrupt", "encrypted", "no_text", "too_large"}
MAX_VERSUCHE = 3


def sha256(pfad: Path) -> str:
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def typ_erkennen(pfad: Path) -> str:
    with open(pfad, "rb") as f:
        kopf = f.read(4096)
    if not kopf:
        return "leer"
    if b"%PDF" in kopf[:1024]:
        return "pdf"
    text = kopf.decode("latin-1")
    if re.search(r"(?mi)^(from|received|subject|message-id|return-path|date|mime-version):", text) \
            and re.match(r"^[\x21-\x7e]+:", text.lstrip()):
        return "mail"
    return "unbekannt"


# ---------- 1 spiegeln ----------

def spiegeln(cfg, con, ordner=None, muster=None, limit=None, log=print) -> dict:
    """Alle Quellordner spiegeln. Ist das NAS weg, bricht der Lauf ab (NasFehler).
    Ein leerer Ordner wird übersprungen, ohne etwas als verschwunden zu markieren."""
    summe = {"gefunden": 0, "neu": 0, "verschwunden": 0}
    leer = []
    for o in ([ordner] if ordner else nas.quellordner(cfg)):
        s = _spiegeln_ordner(cfg, con, o, muster, limit, log)
        if s is None:
            leer.append(o)
            continue
        for k in summe:
            summe[k] += s[k]
    if leer:
        log(f"  leer (nichts als verschwunden markiert): {', '.join(leer)}")
    return summe


def _spiegeln_ordner(cfg, con, ordner, muster, limit, log):
    liste = nas.auflisten(cfg, ordner)  # NasFehler -> Lauf bricht ab
    if not liste:
        return None
    voll = not muster and not limit
    if muster:
        liste = [x for x in liste if fnmatch.fnmatch(x[0].lower(), muster.lower())]
    if limit:
        liste = liste[:limit]
    neu = 0
    max_b = cfg["nas"]["max_mb"] * 1024 * 1024
    for rel, groesse, mtime in liste:
        key = f"{ordner}/{rel}"
        lokal = cfg.originale / key
        alt = con.execute("SELECT * FROM dateien WHERE nas_pfad=?", (key,)).fetchone()
        gesperrt = alt and con.execute("SELECT 1 FROM dokumente WHERE id=? AND status='geloescht'",
                                       (alt["sha256"],)).fetchone()
        if alt and alt["groesse"] == groesse and alt["mtime"] == mtime and (lokal.exists() or gesperrt):
            if alt["verschwunden"]:
                con.execute("UPDATE dateien SET verschwunden=0 WHERE nas_pfad=?", (key,))
            continue
        if groesse > max_b:
            con.execute("INSERT OR REPLACE INTO dateien VALUES (?,?,?,?,0)",
                        (key, groesse, mtime, "too_large:" + key))
            continue
        try:
            nas.holen(cfg, rel, lokal, ordner)
        except nas.NasFehler as e:
            log(f"  übersprungen (vorübergehend): {rel}: {e}")
            continue
        h = sha256(lokal)
        if con.execute("SELECT 1 FROM dokumente WHERE id=? AND status='geloescht'", (h,)).fetchone():
            lokal.unlink()  # in „Prüfen“ gelöscht: Hash bleibt gesperrt
        con.execute("INSERT OR REPLACE INTO dateien VALUES (?,?,?,?,0)", (key, groesse, mtime, h))
        con.commit()
        neu += 1
    verschwunden = 0
    if voll:
        da = {f"{ordner}/{r}" for r, _, _ in liste}
        for r in con.execute("SELECT nas_pfad FROM dateien WHERE nas_pfad LIKE ? AND verschwunden=0",
                             (ordner + "/%",)).fetchall():
            if r["nas_pfad"] not in da:
                con.execute("UPDATE dateien SET verschwunden=1 WHERE nas_pfad=?", (r["nas_pfad"],))
                verschwunden += 1
    con.commit()
    return {"gefunden": len(liste), "neu": neu, "verschwunden": verschwunden}


# ---------- 2 erkennen ----------

def erkennen(cfg, con):
    for r in con.execute("SELECT * FROM dateien ORDER BY nas_pfad").fetchall():
        doc_id = r["sha256"]
        d = db.dok(con, doc_id)
        if d is None:
            con.execute("INSERT INTO dokumente (id, nas_pfad, status, aktualisiert) VALUES (?,?,?,?)",
                        (doc_id, r["nas_pfad"], "neu", db.jetzt()))
        elif d["nas_pfad"] != r["nas_pfad"] and r["nas_pfad"] not in d["dubletten"]:
            d["dubletten"].append(r["nas_pfad"])
            con.execute("UPDATE dokumente SET dubletten=?, version=0 WHERE id=?",
                        (json.dumps(d["dubletten"]), doc_id))
    con.commit()


# ---------- 3 lesen (mit Cache) ----------

def ersatz_anhaenge(cfg, doc_id) -> dict:
    """In „Prüfen“ hochgeladene bessere Fassungen von Mail-Anhängen: {nr: Pfad}."""
    ordner = cfg.nacharbeit / doc_id
    if not ordner.is_dir():
        return {}
    erg = {}
    for p in ordner.glob("anhang-*.pdf"):
        nr = p.stem.removeprefix("anhang-")
        if nr.isdigit():
            erg[int(nr)] = p
    return erg


def lesen(cfg, d: dict, korr: dict) -> dict:
    cache = cfg.arbeit / "lesung" / f"{d['id']}.json"
    ocr = json.loads(korr["ocr"]) if korr.get("ocr") else None
    ersatz = ersatz_anhaenge(cfg, d["id"])
    ersatz_key = {str(nr): sha256(p) for nr, p in sorted(ersatz.items())}
    if cache.exists():
        c = json.loads(cache.read_text(encoding="utf-8"))
        version = LESE_VERSION_MAIL if c.get("typ") == "mail" else LESE_VERSION
        if c.get("lese_version") == version and c.get("ocr") == ocr \
                and c.get("ersatz", {}) == ersatz_key:
            return c
    pfad = cfg.originale / d["nas_pfad"]
    typ = typ_erkennen(pfad)
    if typ == "leer":
        erg = {"typ": "unbekannt", "fehler": ["empty"]}
    elif typ == "pdf":
        erg = {"typ": "pdf", **pdf.lesen(pfad.read_bytes(), cfg, ocr_erzwingen=bool(ocr),
                                          dpi=(ocr or {}).get("dpi"), sprachen=(ocr or {}).get("sprachen"))}
    elif typ == "mail":
        erg = {"typ": "mail", **mail.lesen(pfad.read_bytes(), cfg, ocr_erzwingen=bool(ocr))}
        if ersatz:
            mail.ersetzen(erg, ersatz, cfg)
    else:
        erg = {"typ": "unbekannt", "fehler": ["unsupported"]}
    erg["lese_version"] = LESE_VERSION_MAIL if erg["typ"] == "mail" else LESE_VERSION
    erg["ocr"] = ocr
    erg["ersatz"] = ersatz_key
    schreiben.atomar(cache, json.dumps(erg, ensure_ascii=False))
    erg["neu_gelesen"] = True  # nur im Speicher, nicht im Cache
    return erg


# ---------- 3b leere Mail-Anhänge vom NAS ergänzen ----------

# „… – Anhang <Dateiname>.pdf“: so legt der Tagesbuddy Anhänge einzeln in die Inbox
ANHANG_MUSTER = re.compile(r"\s[–-]\s*Anhang\s+(.+)$", re.IGNORECASE)
# Samsung-Mail gibt die Größe ein paar hundert Byte größer an als die Datei
GROESSE_SPIELRAUM = 2048
UNLESBAR = {"empty", "corrupt", "encrypted", "no_text"}


def _anhang_name(nas_pfad: str) -> str:
    name = PurePosixPath(nas_pfad).name
    m = ANHANG_MUSTER.search(name)
    return (m.group(1) if m else name).strip().lower()


def nas_kandidaten(con) -> dict:
    """Gespiegelte Dateien nach Anhangsname: {name: [{nas_pfad, groesse, sha256}]}."""
    idx = {}
    for r in con.execute("""SELECT f.nas_pfad, f.groesse, f.sha256 FROM dateien f
                            LEFT JOIN dokumente d ON d.id = f.sha256
                            WHERE f.verschwunden=0 AND f.sha256 NOT LIKE 'too_large:%'
                            AND COALESCE(d.typ, '') != 'mail' AND COALESCE(d.status, '') != 'geloescht'"""):
        idx.setdefault(_anhang_name(r["nas_pfad"]), []).append(dict(r))
    return idx


def _passend(a: dict, kandidaten: dict) -> dict | None:
    """Gleicher Name und angegebene Größe passt (ohne Größe keine Zuordnung, Namen wie Scan.pdf sind zu häufig)."""
    g = a.get("groesse")
    if g is None:
        return None
    liste = [k for k in kandidaten.get(a["name"].strip().lower(), [])
             if 0 <= g - k["groesse"] <= GROESSE_SPIELRAUM and k["sha256"] not in a.get("vom_nas_versucht", [])]
    return min(liste, key=lambda k: (g - k["groesse"], k["nas_pfad"]), default=None)


def _fehlende(cfg, d: dict, lesung: dict) -> list:
    """Leere Anhänge einer Mail, mit angegebener Größe (ältere Lesungen haben sie noch nicht)."""
    fehlt = [a for a in lesung.get("anhaenge", []) if a["status"] == "fehlt"]
    if any("groesse" not in a for a in fehlt):
        groessen = mail.angegebene_groessen((cfg.originale / d["nas_pfad"]).read_bytes())
        for a in fehlt:
            a["groesse"] = groessen.get(a["nr"])
    return fehlt


def anhaenge_vom_nas(cfg, con, d: dict, lesung: dict, kandidaten: dict | None = None) -> int:
    """Anhänge, die in der Mail-Datei leer sind, aus einer Datei gleichen Namens und passender Größe
    auf dem NAS ergänzen (z. B. von Samsung-Mail gespeicherte Mails). Gibt die Zahl ergänzter Anhänge zurück."""
    fehlt = _fehlende(cfg, d, lesung)
    if not fehlt:
        return 0
    kandidaten = kandidaten if kandidaten is not None else nas_kandidaten(con)
    ergaenzt = 0
    for a in fehlt:
        k = _passend(a, kandidaten)
        if not k:
            continue
        cache = cfg.arbeit / "lesung" / f"{k['sha256']}.json"
        c = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        if c.get("typ") == "pdf" and c.get("seiten") and not set(c.get("fehler", [])) & UNLESBAR:
            neu = {"status": "ok", "seiten": c["seiten"], "fehler": c.get("fehler", [])}
        else:  # noch nicht gelesen oder kein PDF (z. B. Bild): wie einen Anhang lesen
            lokal = cfg.originale / k["nas_pfad"]
            neu = {"status": "ok"}
            try:
                mail._anhang_lesen(neu, lokal.read_bytes(), a["name"], a["typ"], cfg, False, lesung)
            except Exception:
                neu["status"] = "fehler"
        if neu["status"] != "ok" or not neu.get("seiten"):
            a.setdefault("vom_nas_versucht", []).append(k["sha256"])  # nicht bei jedem Lauf erneut
            continue
        a.update(status="vom_nas", seiten=neu["seiten"], fehler=neu.get("fehler", []),
                 quelle=k["nas_pfad"], quelle_sha256=k["sha256"])
        ergaenzt += 1
    mail.fehler_neu(lesung)
    return ergaenzt


def mails_anhaenge_nachziehen(cfg, con, log=print) -> int:
    """Mails mit leeren Anhängen neu verarbeiten lassen, sobald eine passende Datei auf dem NAS liegt."""
    kandidaten = nas_kandidaten(con)
    n = 0
    for r in con.execute("""SELECT id, nas_pfad FROM dokumente WHERE typ='mail' AND fehler LIKE '%attachment_missing%'
                            AND status NOT IN ('geloescht', 'ersetzt')""").fetchall():
        cache = cfg.arbeit / "lesung" / f"{r['id']}.json"
        if not cache.exists():
            continue
        try:
            fehlt = _fehlende(cfg, dict(r), json.loads(cache.read_text(encoding="utf-8")))
        except OSError:
            continue
        if any(_passend(a, kandidaten) for a in fehlt):
            con.execute("UPDATE dokumente SET version=0, versuche=0 WHERE id=?", (r["id"],))
            n += 1
    con.commit()
    if n:
        log(f"Mails mit leeren Anhängen: {n} haben jetzt eine passende Datei auf dem NAS")
    return n


def fehlende_anhaenge(cfg, con) -> list[dict]:
    """Alle noch leeren Mail-Anhänge, z. B. als Liste für den Tagesbuddy."""
    liste = []
    for r in con.execute("""SELECT id, nas_pfad, felder FROM dokumente WHERE typ='mail'
                            AND fehler LIKE '%attachment_missing%' AND status NOT IN ('geloescht', 'ersetzt')"""):
        cache = cfg.arbeit / "lesung" / f"{r['id']}.json"
        if not cache.exists():
            continue
        f = json.loads(r["felder"] or "{}")
        for a in _fehlende(cfg, dict(r), json.loads(cache.read_text(encoding="utf-8"))):
            liste.append({"datum": f.get("datum") or "", "absender": f.get("absender") or "",
                          "betreff": f.get("betreff") or "", "anhang": a["name"], "groesse": a.get("groesse"),
                          "mail": r["nas_pfad"]})
    return sorted(liste, key=lambda x: (x["datum"], x["mail"]), reverse=True)


# ---------- 4-6 felder, sortieren, schreiben ----------

def verarbeiten(cfg, con, d: dict, ereignisse: list | None = None) -> str:
    """Felder, Sortieren, Schreiben für ein Dokument. Themenwechsel landen in `ereignisse` (für log.md)."""
    alt_thema = d["felder"].get("thema") if d.get("md_pfad") else None
    korr = db.korrekturen(con, d["id"])
    lesung = lesen(cfg, d, korr)
    if lesung.pop("neu_gelesen", False) and d.get("verified_at"):
        d["verified_at"] = None  # Inhalt neu erzeugt -> wieder ungeprüft (OKF)
    if lesung["typ"] == "mail" and any(a["status"] == "fehlt" for a in lesung.get("anhaenge", [])):
        anhaenge_vom_nas(cfg, con, d, lesung)  # Ergebnis (auch Größen, Fehlversuche) in die Lesung
        schreiben.atomar(cfg.arbeit / "lesung" / f"{d['id']}.json", json.dumps(lesung, ensure_ascii=False))
    fehler = list(lesung.get("fehler", []))
    alter_pfad = cfg.ablage / d["md_pfad"] if d.get("md_pfad") else None
    nas_url = nas.smb_url(cfg, d["nas_pfad"])

    if set(fehler) & OHNE_MD:
        if alter_pfad and alter_pfad.exists():
            alter_pfad.unlink()
        _speichern(con, d, lesung["typ"], "pruefen", fehler, [], {}, None)
        return "pruefen"

    if lesung["typ"] == "mail":
        f, pruefen = felder.mail_felder(lesung["kopf"])
        voll = "\n".join([lesung["text"]] + [s["text"] for a in lesung["anhaenge"]
                                             for s in a.get("seiten", [])])
        if lesung["werbung"] and not korr.get("ablegen"):
            if alter_pfad and alter_pfad.exists():
                alter_pfad.unlink()
            _speichern(con, d, "mail", "ignoriert", [], [], f, None)
            return "ignoriert"
    else:
        erste = lesung["seiten"][0]["text"] if lesung["seiten"] else ""
        f, pruefen = felder.brief_felder(erste, PurePosixPath(d["nas_pfad"]).name,
                                        cfg.daten.get("eigene_namen", []), _stand(cfg, con, d))
        voll = "\n".join(s["text"] for s in lesung["seiten"])

    for k in ("absender", "empfaenger", "datum", "betreff"):
        if korr.get(k):
            f[k] = korr[k]
            if k in pruefen:
                pruefen.remove(k)
    if f.get("datum") and f["datum"] > date.today().isoformat() and "datum" not in pruefen \
            and not (korr.get("datum") and korr.get("datum_zukunft_ok")):
        # Datum in der Zukunft: Lesefehler, falsch gestellte Uhr beim Absender einer Mail oder Tippfehler
        # bei einer Korrektur. Bleibt stehen, kommt aber nach „Prüfen“.
        pruefen.append("datum")
    f["thema"] = korr.get("thema") or felder.thema(cfg.themen, f.get("absender"),
                                                   (f.get("betreff") or "") + "\n" + voll, f.get("betreff"))
    if f.get("datum"):
        f["jahr"] = f["datum"][:4]
    else:
        f["jahr"] = str(date.fromtimestamp((cfg.originale / d["nas_pfad"]).stat().st_mtime).year)
    if pruefen:
        fehler.append("fields_missing")
    if f["thema"] == "Unsortiert" and "thema" not in pruefen:
        pruefen.append("thema")

    d.update(felder=f, pruefen=pruefen, fehler=",".join(fehler), typ=lesung["typ"], nas_url=nas_url)
    pfad = schreiben.dokument(cfg, d, lesung, alter_pfad)
    status = "fertig" if d.get("verified_at") or (not pruefen and not fehler) else "pruefen"
    md_pfad = str(pfad.relative_to(cfg.ablage))
    _speichern(con, d, lesung["typ"], status, fehler, pruefen, f, md_pfad)
    if ereignisse is not None and alt_thema and alt_thema != f["thema"]:
        titel = (f.get("betreff") or PurePosixPath(d["nas_pfad"]).stem).replace("]", ")")
        ereignisse.append(f"**Thema geändert**: [{titel}]({quote(md_pfad)}) von {alt_thema} nach {f['thema']}.")
    return status


def _stand(cfg, con, d) -> date | None:
    """Änderungszeit des Originals (auf dem NAS, sonst der Spiegelkopie): obere Grenze für das Datum eines Briefs."""
    r = con.execute("SELECT mtime FROM dateien WHERE nas_pfad=?", (d["nas_pfad"],)).fetchone()
    try:
        if r and r["mtime"]:
            return date.fromisoformat(r["mtime"][:10])
        return date.fromtimestamp((cfg.originale / d["nas_pfad"]).stat().st_mtime)
    except (OSError, ValueError):
        return None


def _speichern(con, d, typ, status, fehler, pruefen, f, md_pfad):
    con.execute("""UPDATE dokumente SET typ=?, status=?, fehler=?, pruefen=?, felder=?, md_pfad=?,
                   version=?, versuche=0, verified_at=?, aktualisiert=? WHERE id=?""",
                (typ, status, ",".join(fehler), json.dumps(pruefen), json.dumps(f, ensure_ascii=False),
                 md_pfad, SCHREIB_VERSION, d.get("verified_at"), db.jetzt(), d["id"]))
    con.commit()


def mails_veraltet(cfg, con):
    """Mails, deren Lesung älter als LESE_VERSION_MAIL ist, neu verarbeiten lassen (PDFs nicht)."""
    for r in con.execute("SELECT id FROM dokumente WHERE typ='mail' AND status NOT IN ('geloescht', 'ersetzt')").fetchall():
        cache = cfg.arbeit / "lesung" / f"{r['id']}.json"
        if cache.exists() and json.loads(cache.read_text(encoding="utf-8")).get("lese_version") != LESE_VERSION_MAIL:
            con.execute("UPDATE dokumente SET version=0, versuche=0 WHERE id=?", (r["id"],))
    con.commit()


def _gelesene_anhaenge(lesung) -> int:
    return sum(1 for a in lesung.get("anhaenge", []) if a.get("seiten"))


def mails_neu_exportiert(cfg, con, log=print) -> int:
    """Gleiche Message-ID (mit gleichem Betreff und Datum), anderer Inhalt = dieselbe Mail neu exportiert (z. B. jetzt mit Anhängen).
    Behalten wird die Fassung mit den meisten gelesenen Anhängen; die anderen werden „ersetzt“:
    ihre .md verschwindet, ihr NAS-Pfad steht als Dublette bei der behaltenen Fassung."""
    gruppen = {}
    for r in con.execute("SELECT id FROM dokumente WHERE typ='mail' AND status IN ('fertig','pruefen','ignoriert')"):
        cache = cfg.arbeit / "lesung" / f"{r['id']}.json"
        if not cache.exists():
            continue
        lesung = json.loads(cache.read_text(encoding="utf-8"))
        kopf = lesung.get("kopf") or {}
        if kopf.get("message_id"):  # Betreff und Datum müssen auch passen (manche Programme vergeben IDs doppelt)
            schluessel = (kopf["message_id"], kopf.get("betreff"), kopf.get("datum"))
            gruppen.setdefault(schluessel, []).append((_gelesene_anhaenge(lesung), r["id"]))
    ersetzt = 0
    for liste in gruppen.values():
        if len(liste) < 2:
            continue
        liste.sort(reverse=True)
        behalten = db.dok(con, liste[0][1])
        for _, doc_id in liste[1:]:
            alt = db.dok(con, doc_id)
            if alt["md_pfad"]:
                (cfg.ablage / alt["md_pfad"]).unlink(missing_ok=True)
            for p in [alt["nas_pfad"]] + alt["dubletten"]:
                if p not in behalten["dubletten"] and p != behalten["nas_pfad"]:
                    behalten["dubletten"].append(p)
            con.execute("UPDATE dokumente SET status='ersetzt', md_pfad=NULL, aktualisiert=? WHERE id=?",
                        (db.jetzt(), doc_id))
            con.execute("INSERT OR IGNORE INTO korrekturen SELECT ?, feld, wert, zeit FROM korrekturen WHERE id=?",
                        (behalten["id"], doc_id))  # deine Korrekturen wandern mit
            ersetzt += 1
        con.execute("UPDATE dokumente SET dubletten=?, version=0 WHERE id=?",
                    (json.dumps(behalten["dubletten"]), behalten["id"]))
        verarbeiten(cfg, con, db.dok(con, behalten["id"]))
    con.commit()
    if ersetzt:
        log(f"Neu exportierte Mails: {ersetzt} ältere Fassungen ersetzt")
    return ersetzt


MIN_TEXT = 200  # kürzere Texte (z. B. „Scan“, Deckblatt) sind als Fingerabdruck zu unsicher


def _fingerabdruck(seiten) -> str | None:
    """Text ohne Leerzeichen, Satzzeichen und Groß/klein: gleich, wenn derselbe Inhalt anders gespeichert wurde."""
    t = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", "".join(s.get("text") or "" for s in seiten or [])).lower())
    return hashlib.sha256(t.encode()).hexdigest() if len(t) >= MIN_TEXT else None


def _ersetzen(cfg, con, alt: dict, behalten: dict):
    """alt bekommt Status „ersetzt“, seine .md verschwindet, sein NAS-Pfad steht als Dublette bei behalten.
    Korrekturen und Beziehungs-Entscheidungen von alt bleiben in der Datenbank (nichts wird gelöscht)."""
    if alt["md_pfad"]:
        (cfg.ablage / alt["md_pfad"]).unlink(missing_ok=True)
    for p in [alt["nas_pfad"]] + alt["dubletten"]:
        if p not in behalten["dubletten"] and p != behalten["nas_pfad"]:
            behalten["dubletten"].append(p)
    con.execute("UPDATE dokumente SET status='ersetzt', md_pfad=NULL, aktualisiert=? WHERE id=?",
                (db.jetzt(), alt["id"]))
    con.execute("UPDATE dokumente SET dubletten=?, version=0 WHERE id=?",
                (json.dumps(behalten["dubletten"]), behalten["id"]))


def pdf_dubletten(cfg, con, log=print) -> int:
    """PDFs mit gleichem Inhalt, aber anderen Bytes (die Byte-Prüfung in `erkennen` sieht sie nicht):
    1. ein einzelnes PDF, das schon als Anhang einer abgelegten Mail drin ist (gleiche Bytes oder gleicher Text),
       z. B. vom Tagesbuddy einzeln in die Inbox gelegt oder im Browser neu gespeichert -> die Mail bleibt;
    2. zwei PDFs mit gleichem Text (z. B. abgeschnittene Kopie) -> die mit den wenigsten Fehlern bleibt.
    Mails untereinander werden hier nie verglichen: Serien-Mails mit gleichem Text sind eigene Schreiben."""
    lesungen = {}
    for r in con.execute("SELECT id, typ FROM dokumente WHERE typ IN ('pdf','mail') AND status IN ('fertig','pruefen','ignoriert')"):
        cache = cfg.arbeit / "lesung" / f"{r['id']}.json"
        if cache.exists():
            lesungen[r["id"]] = (r["typ"], json.loads(cache.read_text(encoding="utf-8")))
    in_mail = {}  # Bytes-Hash oder Text-Fingerabdruck eines Mail-Anhangs -> Mail-ID
    for doc_id, (typ, l) in sorted(lesungen.items()):
        if typ != "mail" or con.execute("SELECT status FROM dokumente WHERE id=?", (doc_id,)).fetchone()[0] == "ignoriert":
            continue
        for a in l.get("anhaenge", []):
            if a.get("seiten"):
                for k in (a.get("sha256"), a.get("quelle_sha256"), _fingerabdruck(a["seiten"])):
                    if k:
                        in_mail.setdefault(k, doc_id)
    ersetzt = 0
    neu_schreiben = set()
    gleich = {}
    for doc_id, (typ, l) in sorted(lesungen.items()):
        if typ != "pdf":
            continue
        fp = _fingerabdruck(l.get("seiten"))
        mail_id = in_mail.get(doc_id) or (fp and in_mail.get(fp))
        if mail_id:
            _ersetzen(cfg, con, db.dok(con, doc_id), db.dok(con, mail_id))
            neu_schreiben.add(mail_id)
            ersetzt += 1
        elif fp:
            gleich.setdefault(fp, []).append((len(l.get("fehler", [])), doc_id))
    for liste in gleich.values():
        if len(liste) < 2:
            continue
        liste.sort()
        for _, doc_id in liste[1:]:
            _ersetzen(cfg, con, db.dok(con, doc_id), db.dok(con, liste[0][1]))
            con.execute("INSERT OR IGNORE INTO korrekturen SELECT ?, feld, wert, zeit FROM korrekturen WHERE id=?",
                        (liste[0][1], doc_id))  # gleicher Inhalt: deine Korrekturen wandern mit
            neu_schreiben.add(liste[0][1])
            ersetzt += 1
    for doc_id in sorted(neu_schreiben):
        verarbeiten(cfg, con, db.dok(con, doc_id))
    con.commit()
    if ersetzt:
        log(f"Gleicher Inhalt, andere Datei: {ersetzt} PDFs als Dublette abgelegt")
    return ersetzt


def indizes_neu(cfg, con):
    docs = [db.dok(con, r["id"]) for r in con.execute(
        "SELECT id FROM dokumente WHERE md_pfad IS NOT NULL AND status IN ('fertig','pruefen')")]
    schreiben.indizes(cfg, docs)


def lauf(cfg, ordner=None, muster=None, limit=None, ohne_nas=False, log=print, phasen=("chunks", "beziehungen")) -> dict:
    """phasen: welche Teile von Modul 3a laufen (leer = Modul 3a ganz auslassen)."""
    con = db.verbinden(cfg.db_pfad)
    start = db.jetzt()
    zahlen = {"neu": 0, "verarbeitet": 0, "fertig": 0, "pruefen": 0, "ignoriert": 0, "fehler": 0}
    if shutil.disk_usage(cfg.home).free < 500 * 1024 * 1024:
        raise SystemExit("disk_full: weniger als 500 MB frei - Lauf abgebrochen")
    if not ohne_nas:
        s = spiegeln(cfg, con, ordner, muster, limit, log)
        zahlen["neu"] = s["neu"]
        log(f"Spiegeln: {s['gefunden']} Dateien, {s['neu']} neu kopiert, {s['verschwunden']} auf NAS verschwunden")
    erkennen(cfg, con)

    # too_large-Platzhalter aus dem Spiegeln
    for r in con.execute("SELECT id FROM dokumente WHERE id LIKE 'too_large:%' AND status='neu'"):
        con.execute("UPDATE dokumente SET status='pruefen', fehler='too_large', version=? WHERE id=?",
                    (SCHREIB_VERSION, r["id"]))

    mails_veraltet(cfg, con)
    mails_anhaenge_nachziehen(cfg, con, log)
    offen = con.execute("""SELECT id FROM dokumente WHERE status NOT IN ('geloescht', 'ersetzt')
                           AND version < ? AND versuche < ?""",
                        (SCHREIB_VERSION, MAX_VERSUCHE)).fetchall()
    ereignisse = []
    for r in offen:
        d = db.dok(con, r["id"])
        try:
            status = verarbeiten(cfg, con, d, ereignisse)
            zahlen[status] += 1
            zahlen["verarbeitet"] += 1
            log(f"  {status:9} {d['nas_pfad']}")
        except Exception as e:
            zahlen["fehler"] += 1
            con.execute("UPDATE dokumente SET versuche=versuche+1, status='pruefen', fehler='corrupt' "
                        "WHERE id=?", (d["id"],))
            con.commit()
            log(f"  FEHLER    {d['nas_pfad']}: {e}")
            (cfg.arbeit / "fehler.log").open("a").write(
                f"{db.jetzt()} {d['nas_pfad']}\n{traceback.format_exc()}\n")

    zahlen["ersetzt"] = mails_neu_exportiert(cfg, con, log) + pdf_dubletten(cfg, con, log)

    try:  # Modul 2: Werte und Aliase; ein Fehler hier hält Modul 1 nicht auf
        m2 = modul2.lauf(cfg, log=log)
        zahlen.update({f"m2_{k}": v for k, v in m2.items()})
    except Exception:
        zahlen["m2_fehler"] = 1
        log("  FEHLER    Modul 2, Einzelheiten in arbeit/fehler.log")
        (cfg.arbeit / "fehler.log").open("a").write(f"{db.jetzt()} Modul 2\n{traceback.format_exc()}\n")

    try:  # Modul 3a: Chunks, Embeddings, Beziehungen; läuft schon einer, wird er hier übersprungen
        if not phasen:
            raise BlockingIOError
        m3 = modul3.lauf(cfg, phasen=phasen, log=log)
        zahlen.update({f"m3_{k}": v for k, v in m3.items() if not k.startswith("chunks_") or k == "chunks_neu"})
    except BlockingIOError:
        log("  Modul 3 läuft schon, hier übersprungen" if phasen else "  Modul 3 ausgelassen")
    except Exception:
        zahlen["m3_fehler"] = 1
        log("  FEHLER    Modul 3, Einzelheiten in arbeit/fehler.log")
        (cfg.arbeit / "fehler.log").open("a").write(f"{db.jetzt()} Modul 3\n{traceback.format_exc()}\n")

    indizes_neu(cfg, con)
    if zahlen["verarbeitet"] or zahlen["fehler"]:
        schreiben.log(cfg, [f"**Lauf**: {zahlen['verarbeitet']} verarbeitet ({zahlen['fertig']} fertig, "
                            f"{zahlen['pruefen']} prüfen, {zahlen['ignoriert']} ignoriert), "
                            f"{zahlen['fehler']} Fehler."] + ereignisse)
    probleme = okf.pruefen(cfg.ablage)
    zahlen["okf_probleme"] = len(probleme)
    if probleme:
        schreiben.atomar(cfg.arbeit / "okf-pruefung.txt", "\n".join(probleme) + "\n")
        log(f"OKF-Prüfer: {len(probleme)} Probleme, Liste in {cfg.arbeit / 'okf-pruefung.txt'}")
    con.execute("INSERT INTO laeufe VALUES (?,?,?)", (start, db.jetzt(), json.dumps(zahlen)))
    con.commit()
    log(f"Fertig: {zahlen}")
    return zahlen
