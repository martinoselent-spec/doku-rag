"""Modul 3b: Themen-Wiki (künstliche Daten, LLM ersetzt)."""

import json

import yaml

from doku import modul2, okf, wiki
from doku.lauf import lauf

from test_modul1 import umgebung  # noqa: F401 (Fixture)


def _vorbereiten(umgebung, server):
    cfg, _ = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)  # Module 1, 2, 3a mit Ersatz-LLM
    return cfg, wiki.verbinden(cfg.db_pfad)


def test_freie_werte():
    erlaubt = [{"art": "betrag", "wert": "120.00", "waehrung": "EUR", "roh": "120,00 €"},
               {"art": "datum", "wert": "2026-03-14", "roh": "14.03.2026"},
               {"art": "kennung", "typ": "Aktenzeichen", "wert": "123/456", "roh": "123/456"}]
    assert wiki.freie_werte("Der Beitrag beträgt 120,00 € ab 14.03.2026.", erlaubt) == []
    assert wiki.freie_werte("Der Beitrag beträgt 130,00 € ab 15.03.2026.", erlaubt) == ["130,00 €", "15.03.2026"]
    assert wiki.freie_werte("Vertrag 987654321 seit 2024", erlaubt) == ["987654321"]  # Jahreszahl allein ist ok
    assert wiki.freie_werte("innerhalb eines Monats", erlaubt) == []


def test_plan(umgebung, server):
    cfg, con = _vorbereiten(umgebung, server)
    p = wiki.plan(cfg, con)
    assert p["seiten"] and all(z["dokumente"] >= 1 and z["stapel"] >= 1 for z in p["seiten"])
    assert "Unsortiert" not in p["themen"]
    text = wiki.plan_text(p)
    assert "| **Summe** |" in text and "Jahresseiten:" in text


def test_wiki_lauf(umgebung, server):
    cfg, con = _vorbereiten(umgebung, server)
    alle = wiki.seiten(cfg, con)
    (thema, jahr), docs = next((k, v) for k, v in sorted(alle.items()) if k[0] == "Behörden")
    w1 = modul2.dok_werte(con, docs[0]["id"])[0]
    prompts = []
    alt_post = wiki.llm._post

    def post(url, body, timeout, api_key=""):
        prompts.append(body["messages"][0]["content"])
        return alt_post(url, body, timeout, api_key)
    wiki.llm._post = post
    server.antwort = {
        "ueberblick": [{"text": "{{A1}} schickte einen Bescheid vom {{D1.W1}}.", "quellen": ["D1"]},
                       {"text": "Ohne Quelle erfunden.", "quellen": []},
                       {"text": "Quelle gibt es nicht.", "quellen": ["D99"]}],
        "vertraege": [{"text": "Zu zahlen sind 999,00 € bis 01.01.2027.", "quellen": ["D1"]}],
        "verlauf": [{"text": "Bescheid erhalten.", "quellen": ["D1"]}],
        "offen": [{"text": "Wert {{D1.W77}} fehlt.", "quellen": ["D1"]}],
        "widersprueche": []}
    try:
        z = wiki.lauf(cfg, themen=[thema], jahre=[jahr], log=lambda *_: None)
    finally:
        wiki.llm._post = alt_post
    assert z["neu"] == 1 and z["fehler"] == 0
    p = prompts[-1]
    assert "{{D1.W1}}" in p and "{{A1}}" in p and docs[0]["id"] not in p  # nur Kürzel, keine langen IDs

    st = con.execute("SELECT * FROM wiki_stand WHERE seite=?", (f"{thema}|{jahr}",)).fetchone()
    assert st["status"] == "ok" and st["verworfen"] == 2  # zwei Aussagen ohne gültige Quelle
    roh = json.loads(st["roh"])
    assert roh["ueberblick"][0]["text"].startswith("{{akteur:") and f"{{{{wert:{docs[0]['id'][:12]}#1}}}}" in \
        roh["ueberblick"][0]["text"]

    pfad = wiki.seite_pfad(cfg, thema, jahr)
    text = pfad.read_text(encoding="utf-8")
    fm = yaml.safe_load(text.split("---\n")[1])
    assert fm["type"] == "Thema" and fm["status"] == "draft" and fm["x-doku-wiki"]["dokumente"] == len(docs)
    assert "{{" not in text and wiki._wert_anzeige(w1) in text and "../../akteure/" in text
    assert "Ohne Quelle erfunden" not in text
    gruende = {f["grund"] for f in wiki.pruefen_liste(con)}
    assert any(g.startswith("Wert im Text ohne Platzhalter") and "999,00 €" in g for g in gruende)
    assert "Platzhalter auf unbekannten Wert" in gruende
    assert okf.pruefen(cfg.ablage) == []
    assert (cfg.ablage / "wiki" / f"{thema}.md").exists() and (cfg.ablage / "wiki" / "regeln.md").exists()

    # Notizen bleiben, zweiter Lauf ruft kein LLM
    pfad.write_text(text.replace("# Notizen\n", "# Notizen\n\nMeine Wiki-Notiz\n"), encoding="utf-8")
    n = server.chat_aufrufe
    z2 = wiki.lauf(cfg, themen=[thema], jahre=[jahr], log=lambda *_: None)
    assert z2["unveraendert"] == 1 and server.chat_aufrufe == n
    assert "Meine Wiki-Notiz" in pfad.read_text(encoding="utf-8")

    # Prüfen: Aussage entfernen bzw. als richtig bestätigen; wirkt ohne LLM
    f = next(f for f in wiki.pruefen_liste(con) if "999" in f["grund"])
    wiki.entscheiden(con, f["seite"], f["schluessel"], "entfernen")
    g = next(f for f in wiki.pruefen_liste(con) if f["grund"] == "Platzhalter auf unbekannten Wert")
    wiki.entscheiden(con, g["seite"], g["schluessel"], "ok")
    wiki.schreiben_alle(cfg, con)
    text = pfad.read_text(encoding="utf-8")
    assert "999" not in text and "Meine Wiki-Notiz" in text
    assert wiki.pruefen_liste(con) == []
    assert yaml.safe_load(text.split("---\n")[1])["status"] == "stable"

    # Geänderte Regeln: Seite wird neu erzeugt
    r = cfg.ablage / "wiki" / "regeln.md"
    r.write_text(r.read_text(encoding="utf-8") + "\n7. Neue Regel.\n", encoding="utf-8")
    z3 = wiki.lauf(cfg, themen=[thema], jahre=[jahr], log=lambda *_: None)
    assert z3["neu"] == 1 and server.chat_aufrufe == n + 1


def test_einpflegen_und_stapel(umgebung, server):
    cfg, con = _vorbereiten(umgebung, server)
    (thema, jahr), docs = next((k, v) for k, v in sorted(wiki.seiten(cfg, con).items()) if len(v) >= 2)
    cfg.daten["wiki"] = {"dok_je_stapel": 1}
    server.antwort = {"ueberblick": [{"text": "Eine Aussage.", "quellen": ["D1"]}], "vertraege": [], "verlauf": [],
                      "offen": [], "widersprueche": []}
    n = server.chat_aufrufe
    z = wiki.lauf(cfg, themen=[thema], jahre=[jahr], log=lambda *_: None)
    assert z["neu"] == 1 and server.chat_aufrufe == n + len(docs)  # ein Aufruf je Stapel

    # Abbruch mitten in einer Seite: Zwischenstand bleibt, der nächste Lauf pflegt nur den Rest ein
    key = f"{thema}|{jahr}"
    st = con.execute("SELECT signaturen FROM wiki_stand WHERE seite=?", (key,)).fetchone()
    sig = json.loads(st["signaturen"])
    sig.pop(docs[-1]["id"])
    con.execute("UPDATE wiki_stand SET signaturen=?, status='teilweise' WHERE seite=?", (json.dumps(sig), key))
    con.commit()
    n = server.chat_aufrufe
    z = wiki.lauf(cfg, themen=[thema], jahre=[jahr], log=lambda *_: None)
    assert z["fortgeschrieben"] == 1 and server.chat_aufrufe == n + 1

    # Server weg: Lauf bricht ab, ohne Seiten kaputt zu machen
    wiki.zuruecksetzen(cfg, con, [thema], [jahr])
    server.weg = True
    z = wiki.lauf(cfg, log=lambda *_: None)
    assert z["fehler"] >= 1
    assert okf.pruefen(cfg.ablage) == []


def test_web_wiki(umgebung, server):
    import importlib

    from fastapi.testclient import TestClient

    import doku.web
    cfg, con = _vorbereiten(umgebung, server)
    (thema, jahr), _ = sorted(wiki.seiten(cfg, con).items())[0]
    server.antwort = {"ueberblick": [{"text": "Es sind 4711,00 € offen.", "quellen": ["D1"]}], "vertraege": [],
                      "verlauf": [], "offen": [], "widersprueche": []}
    wiki.lauf(cfg, themen=[thema], jahre=[jahr], log=lambda *_: None)
    c = TestClient(importlib.reload(doku.web).app)
    assert "1 Wiki-Aussagen" in c.get("/pruefen").text
    key = f"{thema}|{jahr}"
    r = c.get("/wiki", params={"seite": key})
    assert r.status_code == 200 and "Wert im Text ohne Platzhalter" in r.text and "type: Thema" in r.text
    f = wiki.pruefen_liste(con)[0]
    r = c.post("/wiki/entscheiden", data={"seite": key, "schluessel": f["schluessel"], "entscheidung": "entfernen",
                                          "zurueck": key})
    assert r.status_code == 200 and "Nichts zu prüfen" in r.text
    assert "4711" not in wiki.seite_pfad(cfg, thema, jahr).read_text(encoding="utf-8")
