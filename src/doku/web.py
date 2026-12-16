"""Kleine Weboberfläche (Stil LightRAG): Dokumente, Prüfen, Themen."""

import json
import shutil
import threading
import tomllib
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import config, db, modul2, modul3, stammdaten, wiki
from .beziehungen import RELATION_TEXT
from .lauf import indizes_neu, lauf, verarbeiten
from .schreiben import log as log_schreiben

cfg = config.laden()
app = FastAPI(title="doku-rag")
vorlagen = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
_lauf_sperre = threading.Lock()

GRUENDE = {
    "absender": "Absender fehlt", "empfaenger": "Empfänger fehlt", "datum": "Datum fehlt",
    "betreff": "Betreff fehlt", "thema": "Unsortiert", "unsupported": "Dateityp nicht unterstützt",
    "empty": "Datei leer", "corrupt": "nicht lesbar", "encrypted": "verschlüsselt",
    "no_text": "kein Text (auch nach OCR)", "ocr_low": "OCR unsicher", "truncated": "PDF abgeschnitten",
    "attachment_failed": "Anhang gescheitert",
    "attachment_missing": "Anhang fehlt in der Mail-Datei", "too_large": "zu groß", "fields_missing": None,
}


def _modul2(cfg):
    """Modul 2 neu, danach die Akteur-Links der Beziehungen (Modul 3) nachziehen."""
    modul2.lauf(cfg, log=lambda *_: None)
    modul3.md_aktualisieren(cfg)


def _con():
    return modul3.verbinden(cfg.db_pfad)


def _gruende(d, werte=(), m3=()):
    codes = d["pruefen"] + [c for c in (d["fehler"] or "").split(",") if c]
    if d["status"] != "pruefen":
        codes = []
    g = [GRUENDE.get(c, c) for c in dict.fromkeys(codes) if GRUENDE.get(c, c)]
    datum = (d.get("felder") or {}).get("datum")
    if datum and "Datum fehlt" in g:  # Datum da, aber unsicher oder in der Zukunft
        from datetime import date
        g[g.index("Datum fehlt")] = "Datum in der Zukunft" if datum > date.today().isoformat() else "Datum unsicher"
    d["module"] = ["1"] if g else []
    unklar = {}
    for w in werte:
        if w.get("pruefen"):
            unklar[w["grund"]] = unklar.get(w["grund"], 0) + 1
    if unklar:
        d["module"].append("2")
    if m3:
        d["module"].append("3")
    return g + [f"{k} ({n})" if n > 1 else k for k, n in unklar.items()] + list(m3)


def _liste(status=None, q=None):
    con = _con()
    sql, args = "SELECT id FROM dokumente WHERE status != 'neu'", []
    if status == "pruefen":  # Prüfen: offene Fälle aus Modul 1, unklare Werte (2), unbelegte Beziehungen (3)
        sql += " AND (status='pruefen' OR id IN (SELECT id FROM dok_werte WHERE pruefen > 0)" \
               " OR id IN (SELECT dok FROM beziehungen WHERE status='pruefen')" \
               " OR id IN (SELECT dok FROM bez_stand WHERE status='fehler'))"
        sql += " AND status IN ('pruefen','fertig')"
        # von Hand Geprüftes (Felder gespeichert oder „Geprüft“) bleibt draußen, auch nach einem Neulauf
        sql += " AND verified_at IS NULL AND id NOT IN (SELECT id FROM korrekturen WHERE feld IN " \
               "('geprueft','absender','empfaenger','datum','betreff'))"
    elif status:
        sql += " AND status=?"
        args.append(status)
    docs = [db.dok(con, r["id"]) for r in con.execute(sql, args)]
    if q:
        ql = q.lower()
        docs = [d for d in docs if ql in json.dumps(d["felder"], ensure_ascii=False).lower()
                or ql in d["nas_pfad"].lower()]
    m3 = modul3.pruefen_je_dok(con)
    for d in docs:
        d["gruende"] = _gruende(d, modul2.dok_werte(con, d["id"]), m3.get(d["id"], ()))
    docs.sort(key=lambda d: d["felder"].get("datum") or "", reverse=True)
    return docs


@app.get("/")
def dokumente(request: Request, status: str = "", q: str = ""):
    con = _con()
    letzter = con.execute("SELECT * FROM laeufe ORDER BY start DESC LIMIT 1").fetchone()
    zaehl = dict(con.execute("SELECT status, COUNT(*) FROM dokumente GROUP BY status").fetchall())
    return vorlagen.TemplateResponse(request, "dokumente.html", {
        "reiter": "dokumente", "docs": _liste(status or None, q), "status": status, "q": q,
        "zaehl": zaehl, "letzter": dict(letzter) if letzter else None,
        "laeuft": _lauf_sperre.locked(), "m3": modul3.status(cfg, con)})


@app.get("/pruefen")
def pruefen(request: Request):
    modul = request.query_params.get("modul", "")
    docs = [d for d in _liste("pruefen") if not modul or modul in d["module"]]
    con = wiki.verbinden(cfg.db_pfad)
    vorschlaege = con.execute("SELECT COUNT(*) FROM alias_vorschlaege").fetchone()[0]
    wiki_pruefen = con.execute("SELECT COUNT(DISTINCT seite || schluessel) FROM wiki_pruefen").fetchone()[0]
    return vorlagen.TemplateResponse(request, "pruefen.html", {
        "reiter": "pruefen", "docs": docs, "themen": list(cfg.themen) + ["Unsortiert"], "modul": modul,
        "vorschlaege": vorschlaege, "wiki_pruefen": wiki_pruefen})


@app.get("/dok/{doc_id}")
def detail(request: Request, doc_id: str, fehler: str = ""):
    con = _con()
    d = db.dok(con, doc_id)
    if not d:
        raise HTTPException(404)
    werte = modul2.dok_werte(con, doc_id)
    d["gruende"] = _gruende(d, werte, modul3.pruefen_je_dok(con).get(doc_id, ()))
    for w in werte:
        w["schluessel"] = modul2.werte.schluessel(w)
    md = ""
    if d["md_pfad"] and (cfg.ablage / d["md_pfad"]).exists():
        md = (cfg.ablage / d["md_pfad"]).read_text(encoding="utf-8")
    anhaenge = []
    cache = cfg.arbeit / "lesung" / f"{doc_id}.json"
    if d["typ"] == "mail" and cache.exists():
        anhaenge = json.loads(cache.read_text(encoding="utf-8")).get("anhaenge", [])
    return vorlagen.TemplateResponse(request, "detail.html", {
        "reiter": "pruefen", "d": d, "md": md, "fehler": "Datum bitte als JJJJ-MM-TT eingeben, z. B. 2026-11-20"
        if fehler == "datum" else "", "korr": db.korrekturen(con, doc_id), "anhaenge": anhaenge,
        "werte": werte, "akteure": [dict(r) for r in con.execute(
            "SELECT k.rolle, a.id, a.name FROM dok_akteure k JOIN akteure a ON a.id=k.akteur WHERE k.dok=?",
            (doc_id,))],
        "themen": list(cfg.themen) + ["Unsortiert"],
        "beziehungen": modul3.dok_beziehungen(con, doc_id), "relation_text": RELATION_TEXT,
        "ist_pdf": (cfg.originale / d["nas_pfad"]).suffix.lower() == ".pdf"})


@app.get("/original/{doc_id}")
def original(doc_id: str):
    d = db.dok(_con(), doc_id)
    pfad = cfg.originale / d["nas_pfad"] if d else None
    if not pfad or not pfad.exists():
        raise HTTPException(404)
    typ = "application/pdf" if pfad.suffix.lower() == ".pdf" else "text/plain; charset=utf-8"
    return FileResponse(pfad, media_type=typ, content_disposition_type="inline")


@app.get("/md/{doc_id}")
def md_text(doc_id: str):
    """Die erzeugte .md als reiner Text, z. B. zum Lesen auf dem Handy."""
    d = db.dok(_con(), doc_id)
    pfad = cfg.ablage / d["md_pfad"] if d and d["md_pfad"] else None
    if not pfad or not pfad.exists():
        raise HTTPException(404)
    return FileResponse(pfad, media_type="text/plain; charset=utf-8", content_disposition_type="inline")


def _neu(con, *doc_ids):
    """Dokumente sofort neu verarbeiten, damit die Änderung gleich sichtbar ist."""
    cfg.themen_neu_laden()
    ereignisse = []
    for doc_id in doc_ids:
        verarbeiten(cfg, con, db.dok(con, doc_id), ereignisse)
    _modul2(cfg)
    indizes_neu(cfg, con)
    if ereignisse:
        log_schreiben(cfg, ereignisse)


@app.post("/dok/{doc_id}/felder")
def felder_speichern(doc_id: str, absender: str = Form(""), empfaenger: str = Form(""),
                     datum: str = Form(""), betreff: str = Form(""), thema: str = Form("")):
    from datetime import date
    datum = datum.strip().replace("\u2011", "-").replace("\u2013", "-")
    try:  # ein Datum in der Zukunft ist erlaubt (z. B. Termin), bleibt aber in „Prüfen“, bis „Geprüft“
        if datum:
            datum = date.fromisoformat(datum).isoformat()
    except ValueError:
        return RedirectResponse(f"/dok/{doc_id}?fehler=datum", 303)
    con = _con()
    # Ein von dir gespeichertes Zukunftsdatum (z. B. Termin) gilt als bestätigt und kommt nicht wieder nach „Prüfen“
    db.korrektur_setzen(con, doc_id, "datum_zukunft_ok",
                        "1" if datum and datum > date.today().isoformat() else "")
    for k, v in (("absender", absender), ("empfaenger", empfaenger), ("datum", datum),
                 ("betreff", betreff), ("thema", thema)):
        db.korrektur_setzen(con, doc_id, k, v.strip())
    db.korrektur_setzen(con, doc_id, "geprueft", db.jetzt())  # nicht mehr in „Prüfen“
    _neu(con, doc_id)
    return RedirectResponse(f"/dok/{doc_id}", 303)


@app.post("/dok/{doc_id}/ocr")
def ocr(doc_id: str, dpi: int = Form(400), sprachen: str = Form("deu+eng")):
    con = _con()
    db.korrektur_setzen(con, doc_id, "ocr", json.dumps({"dpi": dpi, "sprachen": sprachen}))
    con.execute("UPDATE dokumente SET versuche=0 WHERE id=?", (doc_id,))
    _neu(con, doc_id)
    return RedirectResponse(f"/dok/{doc_id}", 303)


@app.post("/dok/{doc_id}/geprueft")
def geprueft(doc_id: str):
    con = _con()
    con.execute("UPDATE dokumente SET verified_at=?, version=0 WHERE id=?", (db.jetzt(), doc_id))
    db.korrektur_setzen(con, doc_id, "geprueft", db.jetzt())  # bleibt, auch wenn ein Neulauf verified_at löscht
    _neu(con, doc_id)
    return RedirectResponse("/pruefen", 303)


@app.post("/dok/{doc_id}/ablegen")
def ablegen(doc_id: str):
    con = _con()
    db.korrektur_setzen(con, doc_id, "ablegen", "1")
    _neu(con, doc_id)
    return RedirectResponse(f"/dok/{doc_id}", 303)


@app.post("/dok/{doc_id}/anhang/{nr}")
async def anhang_ersetzen(doc_id: str, nr: int, datei: UploadFile = File(...)):
    """Bessere Fassung eines Mail-Anhangs nach Ablage/nacharbeit/<id>/anhang-<nr>.pdf.
    Die Nummer bleibt, so bleibt der Anhang sicher bei seiner Mail."""
    con = _con()
    d = db.dok(con, doc_id)
    if not d or d["typ"] != "mail":
        raise HTTPException(404)
    daten = await datei.read()
    if not daten.startswith(b"%PDF"):
        raise HTTPException(400, "Nur PDF-Dateien")
    ziel = cfg.nacharbeit / doc_id / f"anhang-{nr}.pdf"
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(ziel.name + ".part")
    tmp.write_bytes(daten)
    tmp.replace(ziel)
    db.korrektur_setzen(con, doc_id, f"anhang-{nr}", ziel.name)
    _neu(con, doc_id)
    return RedirectResponse(f"/dok/{doc_id}", 303)


@app.post("/pruefen/thema")
def thema_fuer_mehrere(ids: list[str] = Form([]), thema: str = Form(...)):
    con = _con()
    for doc_id in ids:
        db.korrektur_setzen(con, doc_id, "thema", thema)
    if ids:
        _neu(con, *ids)
    return RedirectResponse("/pruefen", 303)


@app.post("/dok/{doc_id}/loeschen")
def loeschen(doc_id: str, zurueck: str = Form("/pruefen")):
    """.md und Spiegelkopie weg, Hash gesperrt. Das Original auf dem NAS bleibt unberührt.
    Entscheidungen zu anderen Dokumenten (Beziehungen, Werte, Felder) bleiben, wie sie sind."""
    con = _con()
    d = db.dok(con, doc_id)
    if not d:
        raise HTTPException(404)
    if d["md_pfad"]:
        (cfg.ablage / d["md_pfad"]).unlink(missing_ok=True)
    for p in [d["nas_pfad"]] + d["dubletten"]:
        (cfg.originale / p).unlink(missing_ok=True)
    shutil.rmtree(cfg.nacharbeit / doc_id, ignore_errors=True)
    con.execute("UPDATE dokumente SET status='geloescht', md_pfad=NULL, aktualisiert=? WHERE id=?",
                (db.jetzt(), doc_id))
    con.commit()
    modul3.entfernen(con, doc_id)  # Textabschnitte und Beziehungen nur dieses Dokuments, Graph gleich sauber
    _modul2(cfg)  # Akteur-Seiten ohne das gelöschte Dokument
    indizes_neu(cfg, con)
    if not zurueck.startswith("/") or zurueck.startswith("//"):
        zurueck = "/pruefen"
    return RedirectResponse(zurueck, 303)


@app.get("/themen")
def themen(request: Request, fehler: str = ""):
    return vorlagen.TemplateResponse(request, "themen.html", {
        "reiter": "themen", "text": cfg.themen_pfad.read_text(encoding="utf-8"), "fehler": fehler})


@app.post("/themen")
def themen_speichern(request: Request, text: str = Form(...)):
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return vorlagen.TemplateResponse(request, "themen.html", {
            "reiter": "themen", "text": text, "fehler": str(e)})
    cfg.themen_pfad.write_text(text, encoding="utf-8")
    cfg.themen_neu_laden()
    # Nur Unsortiertes ohne manuelle Zuordnung neu prüfen
    con = _con()
    con.execute("""UPDATE dokumente SET version=0 WHERE json_extract(felder,'$.thema')='Unsortiert'
                   AND id NOT IN (SELECT id FROM korrekturen WHERE feld='thema')""")
    con.commit()
    return RedirectResponse("/themen", 303)


@app.post("/lauf")
def lauf_starten():
    def arbeit():
        with _lauf_sperre:
            lauf(config.laden(), log=lambda *_: None)
    if not _lauf_sperre.locked():
        threading.Thread(target=arbeit, daemon=True).start()
    return RedirectResponse("/", 303)


# ---------- Modul 2: Werte und Aliase ----------

@app.post("/dok/{doc_id}/wert")
def wert_korrigieren(doc_id: str, schluessel: str = Form(...), wert: str = Form(""), aktion: str = Form("setzen")):
    """aktion: setzen (wert übernehmen), verwerfen (kein Wert), zuruecksetzen (Korrektur löschen)."""
    con = _con()
    if aktion == "setzen" and not wert.strip():
        raise HTTPException(400, "Wert fehlt")
    modul2.wert_korrigieren(con, doc_id, schluessel,
                            {"setzen": wert.strip(), "verwerfen": "", "zuruecksetzen": None}[aktion])
    _modul2(cfg)
    return RedirectResponse(f"/dok/{doc_id}#werte", 303)


@app.get("/aliase")
def aliase_seite(request: Request, q: str = ""):
    con = _con()
    akteure = [dict(r) for r in con.execute(
        "SELECT a.*, (SELECT COUNT(DISTINCT dok) FROM dok_akteure WHERE akteur=a.id) AS n FROM akteure a")]
    name_von = {}
    for a in akteure:
        a["schluessel"] = json.loads(a["schluessel"])
        a["aliase"] = json.loads(a["aliase"])
        for k in a["schluessel"]:
            name_von[k] = a
    if q:
        ql = q.lower()
        akteure = [a for a in akteure if any(ql in x.lower() for x in a["aliase"])]
    akteure.sort(key=lambda a: (-a["n"], a["name"].lower()))
    vorschlaege = [dict(r) | {"akteur_a": name_von.get(r["a"]), "akteur_b": name_von.get(r["b"])}
                   for r in con.execute("SELECT * FROM alias_vorschlaege ORDER BY punkte DESC, a")]
    entscheidungen = [dict(r) for r in con.execute("SELECT * FROM alias_entscheidungen ORDER BY zeit DESC")]
    return vorlagen.TemplateResponse(request, "aliase.html", {
        "reiter": "aliase", "akteure": akteure, "vorschlaege": vorschlaege, "entscheidungen": entscheidungen,
        "q": q})


@app.post("/aliase/entscheiden")
def alias_entscheiden(a: str = Form(...), b: str = Form(""), entscheidung: str = Form(...)):
    """zusammen | getrennt (Paar), allein (Schreibweise a von ihrem Akteur abtrennen), zuruecknehmen."""
    if entscheidung not in ("zusammen", "getrennt", "allein", "zuruecknehmen"):
        raise HTTPException(400)
    con = _con()
    modul2.entscheiden(con, a, b, None if entscheidung == "zuruecknehmen" else entscheidung)
    _modul2(cfg)
    indizes_neu(cfg, con)
    return RedirectResponse("/aliase", 303)


@app.post("/aliase/zusammenfuehren")
def akteure_zusammenfuehren(von: str = Form(...), nach: str = Form(...)):
    """Zwei Akteure (nach ID) zusammenführen: je ein Schlüssel beider Seiten wird als „zusammen“ gemerkt."""
    con = _con()
    k = {r["id"]: json.loads(r["schluessel"])[0] for r in con.execute(
        "SELECT id, schluessel FROM akteure WHERE id IN (?,?)", (von, nach))}
    if len(k) != 2:
        raise HTTPException(400, "Akteur nicht gefunden")
    modul2.entscheiden(con, k[von], k[nach], "zusammen")
    _modul2(cfg)
    indizes_neu(cfg, con)
    return RedirectResponse("/aliase", 303)


# ---------- Modul 3a: Suche und Beziehungen ----------

@app.post("/dok/{doc_id}/beziehung")
def beziehung_entscheiden(doc_id: str, schluessel: str = Form(...), entscheidung: str = Form(...)):
    """bestaetigt | verworfen | zuruecknehmen"""
    if entscheidung not in ("bestaetigt", "verworfen", "zuruecknehmen"):
        raise HTTPException(400)
    con = _con()
    modul3.entscheiden(con, doc_id, schluessel, None if entscheidung == "zuruecknehmen" else entscheidung)
    d = db.dok(con, doc_id)
    if d and d["md_pfad"]:
        modul3.md_alle(cfg, con, [d], modul3.akteure_laden(con))
    return RedirectResponse(f"/dok/{doc_id}#beziehungen", 303)


@app.get("/suche")
def suche_seite(request: Request, q: str = "", absender: str = ""):
    from .suche import LeereAnfrage, Suche
    treffer, fehler, erkannt = [], "", []
    if q.strip():
        try:
            suche = Suche(cfg, _con())
            treffer = suche.suchen(q, absender=absender)
            erkannt = suche.absender
        except LeereAnfrage as e:
            fehler = str(e)
        except Exception as e:  # Embedding-Server weg o. Ä.
            fehler = f"Suche nicht möglich: {type(e).__name__}"
        for t in treffer:
            t["felder"] = json.loads(t["felder"] or "{}")
    return vorlagen.TemplateResponse(request, "suche.html", {"reiter": "suche", "q": q, "treffer": treffer,
                                                              "fehler": fehler, "absender": absender,
                                                              "erkannt": erkannt})


# ---------- Modul 3b: Themen-Wiki ----------

@app.get("/wiki")
def wiki_seite(request: Request, seite: str = ""):
    con = wiki.verbinden(cfg.db_pfad)
    seiten = wiki.status(cfg, con)
    md, aktuell = "", None
    if seite:
        aktuell = next((s for s in seiten if s["seite"] == seite), None)
        if not aktuell:
            raise HTTPException(404)
        p = cfg.ablage / aktuell["md"]
        md = p.read_text(encoding="utf-8") if p.exists() else ""
    funde = {}
    for f in wiki.pruefen_liste(con):
        if not seite or f["seite"] == seite:
            funde.setdefault((f["seite"], f["schluessel"]), {**f, "gruende": []})["gruende"].append(f["grund"])
    return vorlagen.TemplateResponse(request, "wiki.html", {
        "reiter": "wiki", "seiten": seiten, "seite": seite, "aktuell": aktuell, "md": md,
        "funde": list(funde.values()), "abschnitte": dict(wiki.ABSCHNITTE)})


@app.post("/wiki/entscheiden")
def wiki_entscheiden(seite: str = Form(...), schluessel: str = Form(...), entscheidung: str = Form(...),
                     zurueck: str = Form("")):
    """ok | entfernen | zuruecknehmen. Danach wird die Seite ohne LLM neu geschrieben."""
    if entscheidung not in ("ok", "entfernen", "zuruecknehmen"):
        raise HTTPException(400)
    con = wiki.verbinden(cfg.db_pfad)
    wiki.entscheiden(con, seite, schluessel, None if entscheidung == "zuruecknehmen" else entscheidung)
    wiki.schreiben_alle(cfg, con)
    return RedirectResponse(f"/wiki?seite={quote(zurueck)}#pruefen" if zurueck else "/wiki#pruefen", 303)


# ---------- Graph der Beziehungen ----------

@app.get("/graph")
def graph_seite(request: Request):
    from . import graph
    return vorlagen.TemplateResponse(request, "graph.html", {"reiter": "graph", **graph.filterwerte(_con()),
                                                              "relation_text": RELATION_TEXT})


@app.get("/graph/daten")
def graph_daten(akteur: str = "", thema: str = "", jahr: str = "", relation: str = "", sachen: str = "",
                stamm: str = "1"):
    from . import graph
    return graph.daten(_con(), akteur, thema, jahr, relation, {"1": True, "0": False}.get(sachen), stamm=stamm != "0")


# ---------- Einstellungen: Stammdaten (Wissensmanifest) ----------

def _einstellungen(request, fehler="", entwurf=None, text=None):
    try:
        eintraege, ladefehler = stammdaten.laden(cfg), ""
    except stammdaten.StammdatenFehler as e:
        eintraege, ladefehler = [], str(e)
    q = request.query_params
    bearbeiten = entwurf or next((e for e in eintraege if e["id"] == q.get("bearbeiten")), None)
    con = _con()
    dok_n = {r["akteur"]: r["n"] for r in con.execute(
        "SELECT akteur, COUNT(DISTINCT dok) n FROM dok_akteure GROUP BY akteur")}
    for e in eintraege:
        e["akteur"] = stammdaten.akteur_id(e)
        e["dokumente"] = dok_n.get(e["akteur"], 0)
    pfad = stammdaten.pfad(cfg)
    return vorlagen.TemplateResponse(request, "einstellungen.html", {
        "reiter": "einstellungen", "eintraege": eintraege, "e": bearbeiten, "arten": stammdaten.ARTEN,
        "alt_id": entwurf.get("alt_id", "") if entwurf else (bearbeiten["id"] if bearbeiten else ""),
        "fehler": fehler or ladefehler, "pfad": str(pfad), "gespeichert": q.get("gespeichert"),
        "veraltet": q.get("veraltet"), "akteure_neu": q.get("zugeordnet"),
        "text": text if text is not None else (pfad.read_text(encoding="utf-8") if pfad.exists() else
                                               stammdaten.text([])),
        "namen": {e["id"]: e["name"] for e in eintraege}})


def _stamm_anwenden() -> str:
    """Nach jeder Änderung: Modul 2 und Akteur-Zuordnung sofort, dann zählen, was Modul 3a neu auswerten müsste."""
    con = _con()
    vorher = {r[0]: r[1:] for r in con.execute("SELECT id, subjekt_akteur, objekt_akteur, status FROM beziehungen")}
    _modul2(cfg)
    indizes_neu(cfg, con)
    nachher = {r[0]: r[1:] for r in con.execute("SELECT id, subjekt_akteur, objekt_akteur, status FROM beziehungen")}
    geaendert = sum(nachher.get(k) != v for k, v in vorher.items())
    return f"/einstellungen?gespeichert=1&veraltet={modul3.veraltet(cfg, con)}&zugeordnet={geaendert}"


@app.get("/einstellungen")
def einstellungen_seite(request: Request):
    return _einstellungen(request)


@app.post("/einstellungen/eintrag")
def eintrag_speichern(request: Request, alt_id: str = Form(""), id: str = Form(""), art: str = Form(...),
                      name: str = Form(""), bezug: str = Form(""), gehoert_zu: str = Form(""),
                      organisation: str = Form(""), schreibweisen: str = Form(""), kennungen: str = Form(""),
                      von: str = Form(""), bis: str = Form(""), notiz: str = Form("")):
    entwurf = {"id": id or alt_id, "art": art, "name": name, "bezug": bezug, "gehoert_zu": gehoert_zu,
               "organisation": organisation, "schreibweisen": schreibweisen, "kennungen": kennungen, "von": von,
               "bis": bis, "notiz": notiz}
    try:
        eintraege = stammdaten.laden(cfg)
        if alt_id:
            i = next(i for i, e in enumerate(eintraege) if e["id"] == alt_id)
            eintraege[i] = entwurf
            neu_id = stammdaten.eintrag_id(entwurf)
            for e in eintraege:  # Verweise auf eine geänderte ID mitnehmen
                if e.get("gehoert_zu") == alt_id:
                    e["gehoert_zu"] = neu_id
        else:
            eintraege.append(entwurf)
        stammdaten.speichern(cfg, eintraege)
    except (stammdaten.StammdatenFehler, StopIteration) as e:
        return _einstellungen(request, str(e) or "Eintrag nicht gefunden", entwurf | {"alt_id": alt_id})
    return RedirectResponse(_stamm_anwenden(), 303)


@app.post("/einstellungen/loeschen")
def eintrag_loeschen(id: str = Form(...)):
    eintraege = [e for e in stammdaten.laden(cfg) if e["id"] != id]
    for e in eintraege:
        if e["gehoert_zu"] == id:
            e["gehoert_zu"] = ""
    stammdaten.speichern(cfg, eintraege)
    return RedirectResponse(_stamm_anwenden(), 303)


@app.post("/einstellungen/text")
def stammdaten_text(request: Request, text: str = Form(...)):
    try:
        eintraege = stammdaten.pruefen(tomllib.loads(text).get("eintrag", []))
    except tomllib.TOMLDecodeError as e:
        return _einstellungen(request, f"Kein gültiges TOML: {e}", text=text)
    except stammdaten.StammdatenFehler as e:
        return _einstellungen(request, str(e), text=text)
    stammdaten.speichern(cfg, eintraege)
    return RedirectResponse(_stamm_anwenden(), 303)
