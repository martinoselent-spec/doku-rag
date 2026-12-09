"""Kleine Weboberfläche (Stil LightRAG): Dokumente, Prüfen, Themen."""

import json
import shutil
import threading
import tomllib
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import config, db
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
    "attachment_failed": "Anhang gescheitert", "too_large": "zu groß", "fields_missing": None,
}


def _con():
    return db.verbinden(cfg.db_pfad)


def _gruende(d):
    codes = d["pruefen"] + [c for c in (d["fehler"] or "").split(",") if c]
    return [GRUENDE.get(c, c) for c in dict.fromkeys(codes) if GRUENDE.get(c, c)]


def _liste(status=None, q=None):
    con = _con()
    sql, args = "SELECT id FROM dokumente WHERE status != 'neu'", []
    if status:
        sql += " AND status=?"
        args.append(status)
    docs = [db.dok(con, r["id"]) for r in con.execute(sql, args)]
    if q:
        ql = q.lower()
        docs = [d for d in docs if ql in json.dumps(d["felder"], ensure_ascii=False).lower()
                or ql in d["nas_pfad"].lower()]
    for d in docs:
        d["gruende"] = _gruende(d)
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
        "laeuft": _lauf_sperre.locked()})


@app.get("/pruefen")
def pruefen(request: Request):
    return vorlagen.TemplateResponse(request, "pruefen.html", {
        "reiter": "pruefen", "docs": _liste("pruefen"), "themen": list(cfg.themen) + ["Unsortiert"]})


@app.get("/dok/{doc_id}")
def detail(request: Request, doc_id: str):
    con = _con()
    d = db.dok(con, doc_id)
    if not d:
        raise HTTPException(404)
    d["gruende"] = _gruende(d)
    md = ""
    if d["md_pfad"] and (cfg.ablage / d["md_pfad"]).exists():
        md = (cfg.ablage / d["md_pfad"]).read_text(encoding="utf-8")
    anhaenge = []
    cache = cfg.arbeit / "lesung" / f"{doc_id}.json"
    if d["typ"] == "mail" and cache.exists():
        anhaenge = json.loads(cache.read_text(encoding="utf-8")).get("anhaenge", [])
    return vorlagen.TemplateResponse(request, "detail.html", {
        "reiter": "pruefen", "d": d, "md": md, "korr": db.korrekturen(con, doc_id), "anhaenge": anhaenge,
        "themen": list(cfg.themen) + ["Unsortiert"],
        "ist_pdf": (cfg.originale / d["nas_pfad"]).suffix.lower() == ".pdf"})


@app.get("/original/{doc_id}")
def original(doc_id: str):
    d = db.dok(_con(), doc_id)
    pfad = cfg.originale / d["nas_pfad"] if d else None
    if not pfad or not pfad.exists():
        raise HTTPException(404)
    typ = "application/pdf" if pfad.suffix.lower() == ".pdf" else "text/plain; charset=utf-8"
    return FileResponse(pfad, media_type=typ, content_disposition_type="inline")


def _neu(con, *doc_ids):
    """Dokumente sofort neu verarbeiten, damit die Änderung gleich sichtbar ist."""
    cfg.themen_neu_laden()
    ereignisse = []
    for doc_id in doc_ids:
        verarbeiten(cfg, con, db.dok(con, doc_id), ereignisse)
    indizes_neu(cfg, con)
    if ereignisse:
        log_schreiben(cfg, ereignisse)


@app.post("/dok/{doc_id}/felder")
def felder_speichern(doc_id: str, absender: str = Form(""), empfaenger: str = Form(""),
                     datum: str = Form(""), betreff: str = Form(""), thema: str = Form("")):
    con = _con()
    for k, v in (("absender", absender), ("empfaenger", empfaenger), ("datum", datum),
                 ("betreff", betreff), ("thema", thema)):
        db.korrektur_setzen(con, doc_id, k, v.strip())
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
    con.commit()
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
def loeschen(doc_id: str):
    """.md und Spiegelkopie weg, Hash gesperrt. Das Original auf dem NAS bleibt unberührt."""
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
    indizes_neu(cfg, con)
    return RedirectResponse("/pruefen", 303)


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
