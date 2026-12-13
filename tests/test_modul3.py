"""Modul 3a: Chunks, Embeddings, Suche, Beziehungen (künstliche Daten, LLM und Embeddings ersetzt)."""

import json
import sqlite3

import yaml

from doku import chunks as ch
from doku import modul3, okf
from doku.beziehungen import akteur_index as bez_index
from doku.beziehungen import beleg_finden, eingabetext, norm
from doku.lauf import lauf
from doku.suche import Absender, Suche, dublette, gruppieren, zeitbezug, zeitraum

from test_modul1 import _status, umgebung  # noqa: F401 (Fixture)


def test_chunks_grenzen():
    p = ch.Packer(ziel=50, max_=80, min_=10, zeichen_je_token=4)
    stuecke = [("original", None, "Hallo,\n\nhier mein Text.\n\nAm 1. Mai 2026 schrieb Max:\n> alt\n> älter\n"),
               ("anhang-1", 1, "Seite eins " * 30), ("anhang-1", 2, "Seite zwei.")]
    cs = ch.chunks(stuecke, p)
    assert [c["quelle"] for c in cs][:2] == ["original", "original"]  # eigener Text und Zitat getrennt
    assert cs[1]["art"] == "zitat"
    assert all(len(c["text"]) <= 80 * 4 + 5 for c in cs)
    assert {c["quelle"] for c in cs} == {"original", "anhang-1"}
    assert not any(c["quelle"] == "original" and c["seite_von"] for c in cs)
    assert "ﬁ" not in ch.chunks([("original", 1, "Auﬁnanzierung")], p)[0]["text"]


def test_textbausteine():
    mail = ("Sehr geehrter Herr Muster,\nanbei die Rechnung.\nMit freundlichen Grüßen\nPflegedienst\n"
            "Confidentiality: This e-mail message together with its attachments, if any, is confidential and may\n"
            "contain information subject to legal privilege. If you are not the intended recipient, delete it.")
    assert ch.bausteine_entfernen(mail) == "Sehr geehrter Herr Muster,\nanbei die Rechnung.\nMit freundlichen Grüßen\nPflegedienst"
    hinweis = ("Steuernummer: 151/153\nDatenschutzhinweis:\nDiese Nachricht beinhaltet vertrauliche Informationen.\n"
               "Von: Max <m@x.de>\nBetreff: Frage")
    assert ch.bausteine_entfernen(hinweis) == "Steuernummer: 151/153\nVon: Max <m@x.de>\nBetreff: Frage"
    assert ch.bausteine_entfernen("Gesendet von Outlook für Android") == ""
    assert ch.bausteine_entfernen("Die Unterlagen sind vertraulich zu behandeln.") == "Die Unterlagen sind vertraulich zu behandeln."
    teile = ch.chunks([("original", None, "Hallo,\n\nTermin am Montag.\n\nThe information in this email is "
                                         "confidential. It is intended solely for the addressee.")], ch.Packer())
    assert "confidential" not in teile[0]["text"] and "Termin am Montag." in teile[0]["text"]


def test_beleg_woertlich():
    st = [("original", 1, "Sehr geehrter Herr Muster,\nanbei erhalten Sie den Be-\nscheid für 2025."),
          ("anhang-1", 2, "Die Prämie beträgt „120,00 €“ jährlich.")]
    assert beleg_finden("anbei erhalten Sie den Bescheid", st) == ("original", 1)
    assert beleg_finden('Die Prämie beträgt "120,00 €"', st) == ("anhang-1", 2)
    assert beleg_finden("Sehr geehrter … für 2025", st) == ("original", 1)
    assert beleg_finden("anbei erhalten Sie die Rechnung", st) is None
    assert beleg_finden("Muster", st) is None  # ein Wort ist kein Beleg
    assert norm("A  b­c") == "a bc"
    text, gekuerzt = eingabetext(st, "Datum: 2026-01-01", 30)
    assert gekuerzt and len(text) == 30


def test_modul3_im_lauf(umgebung, server):
    cfg, con = umgebung
    z = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert z["m3_chunks_neu"] >= 3 and z["m3_embeddings_neu"] > 0
    assert z["m3_bez_belegt"] == 2 and z["m3_bez_pruefen"] == 2  # Brief und Scan: je eine belegt, eine nicht
    con = modul3.verbinden(cfg.db_pfad)
    brief = _status(con)["brief.pdf"]
    bs = modul3.dok_beziehungen(con, brief["id"])
    belegt = [b for b in bs if b["status"] == "belegt"][0]
    assert belegt["seite"] == 1 and belegt["quelle"] == "original"
    assert belegt["subjekt_akteur"]  # Finanzamt kommt aus den Aliasen von Modul 2
    assert [b["grund"] for b in bs if b["status"] == "pruefen"] == ["Beleg nicht wörtlich im Text"]
    assert brief["id"] in modul3.pruefen_je_dok(con)

    # .md: nur Belegtes, mit Link auf die Akteur-Seite; OKF bleibt sauber, Werte von Modul 2 bleiben
    text = (cfg.ablage / brief["md_pfad"]).read_text(encoding="utf-8")
    fm = yaml.safe_load(text.split("---\n")[1])
    assert len(fm["x-doku-beziehungen"]) == 1 and fm["x-doku-werte"]
    assert "# Beziehungen" in text and text.index("# Beziehungen") < text.index("# Werte") < text.index("# Notizen")
    assert "Ende April" not in text
    assert okf.pruefen(cfg.ablage) == []

    # Zweiter Lauf: nichts neu, kein LLM-Aufruf
    aufrufe = server.chat_aufrufe
    z2 = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert z2["m3_bez_dok_neu"] == 0 and z2["m3_chunks_neu"] == 0 and z2["m3_embeddings_neu"] == 0
    assert server.chat_aufrufe == aufrufe and z2["m3_md_geaendert"] == 0

    # Entscheidung in „Prüfen“ bleibt über einen Neulauf erhalten
    offen = [b for b in bs if b["status"] == "pruefen"][0]
    modul3.entscheiden(con, brief["id"], offen["schluessel"], "bestaetigt")
    con.execute("UPDATE bez_stand SET eingabe='alt' WHERE dok=?", (brief["id"],))
    con.commit()
    modul3.lauf(cfg, log=lambda *_: None)
    assert {b["status"] for b in modul3.dok_beziehungen(con, brief["id"])} == {"belegt", "bestaetigt"}
    assert "Ende April" in (cfg.ablage / brief["md_pfad"]).read_text(encoding="utf-8")
    assert brief["id"] not in modul3.pruefen_je_dok(con)

    # Neulauf mit anders formuliertem Beleg: Entscheidung bleibt über die Aussage erhalten und wandert mit
    idx = bez_index(modul3.akteure_laden(con))
    bestaetigt = [b for b in modul3.dok_beziehungen(con, brief["id"]) if b["status"] == "bestaetigt"][0]
    neu = {**bestaetigt, "beleg": bestaetigt["beleg"] + " (anders)", "status": "pruefen", "grund": "x"}
    neu["schluessel"] = modul3.bez_schluessel(neu)
    with con:
        liste = modul3.entscheidungen_anwenden(con, brief["id"], [neu], idx)
    assert [b["status"] for b in liste] == ["bestaetigt"] and liste[0]["grund"] is None
    assert con.execute("SELECT schluessel FROM bez_entscheidungen WHERE dok=?",
                       (brief["id"],)).fetchone()[0] == neu["schluessel"]
    # liefert das LLM die Beziehung gar nicht mehr, bleibt sie bestätigt stehen
    with con:
        liste = modul3.entscheidungen_anwenden(con, brief["id"], [], idx)
    assert [(b["status"], b["relation"]) for b in liste] == [("bestaetigt", bestaetigt["relation"])]

    # alte Entscheidung (nur Schlüssel, Beziehung inzwischen weg): Reparatur holt sie aus einer Sicherung
    sicherung = cfg.home / "sicherung.sqlite"
    with sqlite3.connect(sicherung) as s:
        s.execute("CREATE TABLE beziehungen (dok, schluessel, subjekt, relation, objekt, beleg, quelle, seite)")
        s.execute("INSERT INTO beziehungen VALUES (?,?,?,?,?,?,?,?)", (brief["id"], "altschluessel",
                  bestaetigt["subjekt"], bestaetigt["relation"], bestaetigt["objekt"], "alter Beleg", "original", 1))
    with con:
        con.execute("DELETE FROM bez_entscheidungen")
        con.execute("INSERT INTO bez_entscheidungen (dok, schluessel, entscheidung, zeit) VALUES (?,?,?,?)",
                    (brief["id"], "altschluessel", "verworfen", "2026-12-12"))
    z = modul3.entscheidungen_reparieren(cfg, con, [sicherung], log=lambda *_: None)
    assert z["nachgetragen"] == 1 and z["dokumente_geaendert"] == 1
    assert "verworfen" in {b["status"] for b in modul3.dok_beziehungen(con, brief["id"])}


def test_suche_hybrid(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    treffer = Suche(cfg, con).suchen("Einkommensteuerbescheid Aktenzeichen")
    assert treffer and "Aktenzeichen" in treffer[0]["text"]
    assert Suche(cfg, con).suchen("Beitragsrechnung Versicherungsschein")[0]["quelle"] in ("original", "anhang-1")


def test_zeitbezug_und_dubletten():
    assert zeitbezug("Was war die letzte Mahnung der Bank?") == "neu"
    assert zeitbezug("Neueste Rechnung Telekom") == "neu"
    assert zeitbezug("älteste Police der HUK") == "alt"
    assert zeitbezug("Rechnung Telekom September") is None
    w = set("sehr geehrter herr muster ihre rechnung über 47 85 eur vom 30 09 2026 kundennummer 274830".split())
    a = {"datum": "2026-09-30", "woerter": w, "werte": frozenset({"47.85", "274830"})}
    scan = {**a, "woerter": w - {"sehr"} | {"geehiter"}}  # zweiter Scan, OCR leicht anders
    andere = {**a, "werte": frozenset({"56.94", "274830"})}  # gleicher Absender, anderer Betrag
    spaeter = {**a, "datum": "2026-10-31"}
    assert dublette(a, scan, 0.85) and not dublette(a, andere, 0.85) and not dublette(a, spaeter, 0.85)
    info = {"a": a, "b": andere, "c": scan, "d": spaeter}
    assert gruppieren(["a", "b", "c", "d"], info, 0.85) == [["a", "c"], ["b"], ["d"]]


def test_zeitraum():
    assert zeitraum("Was habe ich im November 2026 bei Google Play gekauft?") == "2026-11"
    assert zeitraum("Rechnung März 2025") == "2025-03"
    assert zeitraum("Abrechnung 3/2025") == "2025-03" and zeitraum("Abrechnung 11.2026") == "2026-11"
    assert zeitraum("Steuerbescheid 2024") is None  # Jahr allein: meist das Steuerjahr
    assert zeitraum("Rechnung über 11.2026,00 EUR") is None and zeitraum("Rechnung November") is None


def test_suche_nachschaerfen(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    s = Suche(cfg, con)
    # zitierte ältere Mail zählt weniger als der eigene Text
    cid, wert = s.hybrid("Einkommensteuerbescheid Aktenzeichen")[0]
    con.execute("UPDATE chunks SET art='zitat' WHERE id=?", (cid,))
    assert dict(s.hybrid("Einkommensteuerbescheid Aktenzeichen"))[cid] == wert * 0.8
    con.execute("UPDATE chunks SET art='text' WHERE id=?", (cid,))
    # Akteur mit fremdem Dokument (Modul 2 zu viel zusammengeführt): zählt nur, wo der Name auch steht
    a = Absender(con)
    ids, woerter = a.erkennen("neuestes Schreiben der HUK")
    huk = a.dokumente(ids, woerter)
    fremd = next(d for (d,) in con.execute("SELECT id FROM dokumente") if d not in huk)
    con.execute("INSERT INTO dok_akteure (dok, akteur, rolle) VALUES (?,?, 'absender')", (fremd, ids[0]))
    a = Absender(con)
    assert fremd in a.doks[ids[0]] and a.dokumente(ids, woerter) == huk
    # Dokument ohne erkannten Absender, das den Namen nennt: nur bei Fragen mit Zeitbezug dabei
    eins = sorted(huk)[0]
    con.execute("DELETE FROM dok_akteure WHERE dok=? AND rolle='absender'", (eins,))
    a = Absender(con)
    assert eins not in a.dokumente(ids, woerter) and eins in a.dokumente(ids, woerter, ohne_absender=True)
    con.rollback()
    # Monat und Jahr in der Frage: gut passende Dokumente aus diesem Monat zuerst
    treffer = s.suchen("Schreiben", top=10)
    daten = [json.loads(t["felder"]).get("datum") or "" for t in treffer]
    monat = next(d[:7] for d in daten[1:] if d and not daten[0].startswith(d[:7]))
    namen = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
             "November", "Dezember"]
    t = s.suchen(f"Schreiben im {namen[int(monat[5:]) - 1]} {monat[:4]}", top=10)
    assert (json.loads(t[0]["felder"]).get("datum") or "").startswith(monat)


def test_suche_dubletten_und_zeit(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    s = Suche(cfg, con)
    treffer = s.suchen("Einkommensteuerbescheid Aktenzeichen")
    assert len({t["dok"] for t in treffer}) == len(treffer)  # ein Treffer je Dokument
    assert all("dubletten" in t for t in treffer)
    # Kopie eines Dokuments mit gleichem Text: wird beim Original als Dublette geführt
    orig = treffer[0]["dok"]
    con.execute("INSERT INTO dokumente (id, felder, md_pfad) SELECT 'kopie', felder, md_pfad FROM dokumente WHERE id=?",
                (orig,))
    con.execute("INSERT INTO chunks (dok, nr, quelle, seite_von, seite_bis, art, text, kopf, embed_hash) "
                "SELECT 'kopie', nr, quelle, seite_von, seite_bis, art, text, kopf, embed_hash FROM chunks WHERE dok=?",
                (orig,))
    con.execute("INSERT INTO chunks_fts (rowid, kopf, text) SELECT id, kopf, text FROM chunks WHERE dok='kopie'")
    con.execute("INSERT INTO dok_werte (id, werte) SELECT 'kopie', werte FROM dok_werte WHERE id=?", (orig,))
    con.commit()
    treffer = s.suchen("Einkommensteuerbescheid Aktenzeichen")
    gruppe = {treffer[0]["dok"]} | {x["id"] for x in treffer[0]["dubletten"]}
    assert {orig, "kopie"} <= gruppe  # Testdaten enthalten den Bescheid schon doppelt
    assert not {orig, "kopie"} & {t["dok"] for t in treffer[1:]}
    # „neueste“: unter den passenden Dokumenten steht das mit dem spätesten Datum vorn
    alle = s.suchen("Schreiben", top=10)
    neu = s.suchen("neuestes Schreiben", top=10)
    daten = [json.loads(t["felder"]).get("datum") for t in neu if json.loads(t["felder"]).get("datum")]
    assert len(alle) >= 2 and daten[0] == max(daten)


def test_fehler_und_wiederaufnahme(umgebung, server):
    cfg, con = umgebung
    server.weg = True  # Server weg: Lauf bricht nach drei Ausfällen ab, Modul 1 und 2 laufen trotzdem
    z = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert "m3_abbruch" in z and z["fertig"] >= 1
    server.weg = False
    server.antwort = "kein json"
    z = modul3.lauf(cfg, log=lambda *_: None)
    assert z["bez_dok_fehler"] >= 1
    con = modul3.verbinden(cfg.db_pfad)
    assert any("LLM-Antwort unbrauchbar" in g for gs in modul3.pruefen_je_dok(con).values() for g in gs)
    server.antwort = None
    z = modul3.lauf(cfg, log=lambda *_: None)  # macht dort weiter, wo es gescheitert ist
    assert z["bez_dok_neu"] >= 1 and z["chunks_neu"] == 0
    assert modul3.pruefen_je_dok(con) and not con.execute("SELECT 1 FROM bez_stand WHERE status='fehler'").fetchone()


def test_sperre(umgebung):
    cfg, _ = umgebung
    import pytest
    with modul3.sperre(cfg):
        with pytest.raises(BlockingIOError):
            modul3.lauf(cfg, log=lambda *_: None)


def test_web_suche_und_beziehungen(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    import importlib

    from fastapi.testclient import TestClient

    from doku import web
    importlib.reload(web)
    c = TestClient(web.app)
    assert "Aktenzeichen" in c.get("/suche", params={"q": "Aktenzeichen Bescheid"}).text
    r = c.get("/pruefen", params={"modul": "3"})
    assert "Beleg nicht wörtlich" in r.text
    con = modul3.verbinden(cfg.db_pfad)
    b = con.execute("SELECT dok, schluessel FROM beziehungen WHERE status='pruefen'").fetchone()
    r = c.post(f"/dok/{b['dok']}/beziehung", data={"schluessel": b["schluessel"], "entscheidung": "verworfen"},
               follow_redirects=False)
    assert r.status_code == 303
    assert "verworfen" in c.get(f"/dok/{b['dok']}").text


def test_abgeschnittene_antwort_wird_nicht_wiederholt(umgebung, server, monkeypatch):
    cfg, _ = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    con.execute("UPDATE bez_stand SET eingabe='alt'")
    con.commit()
    alt_post = server.post

    def abgeschnitten(url, body, timeout, api_key=""):
        r = alt_post(url, body, timeout, api_key)
        if url.endswith("/chat/completions"):
            r["choices"][0].update(message={"content": '{"beziehungen": [{"subj'}, finish_reason="length")
        return r
    from doku import llm
    monkeypatch.setattr(llm, "_post", abgeschnitten)
    vorher = server.chat_aufrufe
    z = modul3.lauf(cfg, log=lambda *_: None)
    n = z["bez_dok_fehler"]
    assert n >= 1 and server.chat_aufrufe - vorher == n  # je Dokument nur ein Aufruf
    z = modul3.lauf(cfg, log=lambda *_: None)
    assert z["bez_dok_aufgegeben"] == n and server.chat_aufrufe - vorher == n


def test_status_und_akteure_nachziehen(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    st = modul3.status(cfg, con)
    assert not st["laeuft"] and st["ende"] and st["chunks"] > 0 and st["belegt"] == 2
    with modul3.sperre(cfg):
        assert modul3.laeuft(cfg)
    # Modul 2 benennt einen Akteur um: Links in # Beziehungen zeigen danach wieder auf eine vorhandene Seite
    con.execute("UPDATE beziehungen SET subjekt_akteur='organisationen/gibt-es-nicht'")
    con.execute("UPDATE bez_stand SET md_stand=NULL")
    con.commit()
    modul3.md_aktualisieren(cfg)
    assert okf.pruefen(cfg.ablage) == []
    from fastapi.testclient import TestClient
    import importlib
    from doku import web
    importlib.reload(web)
    assert "Modul 3a" in TestClient(web.app).get("/").text


def test_graph(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    from doku import graph
    f = graph.filterwerte(con)
    assert f["akteure"] and f["relationen"]
    mit = graph.daten(con, sachen=True)
    assert mit["beziehungen"] == 2  # nur belegte, die unbelegten aus „Prüfen“ fehlen
    k = mit["kanten"][0]
    assert k["belege"][0]["dok"] and k["belege"][0]["beleg"]
    assert {k["from"], k["to"]} <= {n["id"] for n in mit["knoten"]}
    akt = f["akteure"][0]["id"]
    assert all(akt in (kk["from"][2:], kk["to"][2:]) for kk in graph.daten(con, akteur=akt)["kanten"])
    assert graph.daten(con, jahr="1900", sachen=True)["kanten"] == []

    import importlib

    from fastapi.testclient import TestClient

    from doku import web
    importlib.reload(web)
    c = TestClient(web.app)
    assert "vis-network" in c.get("/graph").text
    assert c.get("/graph/daten", params={"sachen": "1"}).json()["beziehungen"] == 2


def test_suche_absender(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    s = Suche(cfg, con)

    def absender(treffer):
        return [json.loads(t["felder"]).get("absender") or "" for t in treffer]
    # Absender aus der Frage erkannt (über die Akteure aus Modul 2), dessen Dokumente zuerst
    t = s.suchen("neuestes Schreiben der HUK")
    assert s.absender == ["huk.example"] and "huk" in absender(t)[0]
    daten = [json.loads(x["felder"]).get("datum") for x in t if "huk" in (json.loads(x["felder"]).get("absender") or "")]
    assert daten == sorted(daten, reverse=True)
    t = s.suchen("Bescheid vom Finanzamt Musterstadt")
    assert s.absender == ["Finanzamt Musterstadt"] and absender(t)[0] == "Finanzamt Musterstadt"
    # Empfänger und allgemeine Wörter erkennen keinen Absender
    s.suchen("Schreiben an Max Muster")
    assert s.absender == []
    s.suchen("Versicherung Beitrag")
    assert s.absender == []
    # Feld „Absender“: Vorrang vor der Frage; andere Dokumente folgen danach
    t = s.suchen("Einkommensteuerbescheid Aktenzeichen", absender="huk")
    assert "huk" in absender(t)[0] and "Finanzamt Musterstadt" in absender(t)


def test_web_suche_absender(umgebung):
    cfg, _ = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    import importlib

    from fastapi.testclient import TestClient

    from doku import web
    importlib.reload(web)
    r = TestClient(web.app).get("/suche", params={"q": "letzte Rechnung der HUK"})
    assert "Zuerst Dokumente von: huk.example (aus der Frage erkannt)" in r.text
