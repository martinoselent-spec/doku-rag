"""Modul 2: Normalisierung und Aliase (künstliche Daten, ohne NAS)."""

import importlib
import json

import yaml

from doku import db, modul2, okf
from doku.aliase import bilden, nennungen, schluessel
from doku.lauf import lauf
from doku.werte import aus_text, betrag_normal, dokument, iban_pruefen

from test_modul1 import _mail, _pdf, _status, umgebung  # noqa: F401 (Fixture)


def _w(text, art=None, datum=None):
    return [w for w in aus_text(text, datum) if art is None or w["art"] == art]


def test_datum():
    for roh in ("14. März 2026", "14.03.26", "14.03.2026", "2026-03-14", "14 March 2026"):
        assert [w["wert"] for w in _w(roh, "datum")] == ["2026-03-14"], roh
    w = _w("am 03/04/2026", "datum")[0]
    assert w["pruefen"] and w["wert"] is None and w["optionen"] == ["2026-04-03", "2026-03-04"]
    assert _w("am 25/04/2026", "datum")[0]["wert"] == "2026-04-25"
    assert _w("31.02.2026") == []  # kein gültiges Datum
    assert _w("geboren 01.01.55", "datum")[0]["optionen"] == ["1955-01-01", "2055-01-01"]


def test_betrag():
    assert betrag_normal("1.234,50") == ["1234.50"]
    assert betrag_normal("1234,5") == ["1234.50"]
    assert betrag_normal("1,234.50") == ["1234.50"]
    assert betrag_normal("12,-") == ["12.00"]
    assert betrag_normal("1,500") == ["1500.00", "1.50"]
    w = _w("Summe 1.234,50 € und EUR 1234,5 und -3,20 EUR, 19 %", "betrag")
    assert [(x["wert"], x["waehrung"]) for x in w] == [("1234.50", "EUR"), ("1234.50", "EUR"), ("-3.20", "EUR")]
    assert _w("USD 1,500", "betrag")[0]["pruefen"]
    assert _w("Rechnung 2026 vom 12.03.2026", "betrag") == []  # Zahlen ohne Währung zählen nicht


def test_iban_und_kennungen():
    assert iban_pruefen("DE89370400440532013000")
    w = _w("IBAN: DE89 3704 0044 0532 0130 00 BIC COBADEFFXXX", "iban")
    assert [x["wert"] for x in w] == ["DE89370400440532013000"] and not w[0].get("pruefen")
    assert _w("IBAN DE12 3456 7890 1234 5678 90", "iban")[0]["grund"] == "IBAN-Prüfsumme falsch"
    assert _w("Bestellnummer TH12ABCD1234EFGH", "iban") == []  # kein IBAN-Land
    assert _w("IBAN DE89 3704 XXXX XXXX 0130 00", "iban") == []  # maskiert
    k = {x["typ"]: x["wert"] for x in _w("Kundennummer: 123 456 789  Datum: 01.02.2024\n"
                                          "Aktenzeichen 12/345/67890 Versicherungsschein-Nr. VS-12345 vom", "kennung")}
    assert k == {"kundennummer": "123456789", "aktenzeichen": "12/345/67890", "versicherungsnummer": "VS-12345"}
    t = _w("Tel.: 0211 / 12 34-5  Fax +49 (0) 211 99887", "telefon")
    assert [(x["typ"], x["wert"]) for x in t] == [("telefon", "+4921112345"), ("fax", "+4921199887")]


def test_fristen():
    assert _w("Bitte zahlen Sie bis zum 30.04.2026.", "frist")[0]["wert"] == "2026-04-30"
    assert _w("zahlbar innerhalb von 14 Tagen ab Rechnungsdatum", "frist", "2026-01-20")[0]["wert"] == "2026-02-03"
    assert _w("innerhalb eines Monats ab Datum dieses Schreibens", "frist", "2026-01-31")[0]["wert"] == "2026-02-28"
    w = _w("Einspruch innerhalb eines Monats nach Bekanntgabe", "frist", "2026-01-31")[0]
    assert w["pruefen"] and w["wert"] is None
    w = _w("Wir melden uns innerhalb von 2 Wochen.", "frist")[0]
    assert not w.get("pruefen") and w["grund"] == "ohne Bezugspunkt"


def test_dokument_nummern_und_korrektur():
    lesung = {"typ": "pdf", "seiten": [{"text": "Datum 14.03.2026, 03/04/2026"}, {"text": "14.03.2026"}]}
    ws = dokument(lesung, "a" * 64)
    assert [(w["id"], w["seite"]) for w in ws] == [("aaaaaaaaaaaa#1", 1), ("aaaaaaaaaaaa#2", 1), ("aaaaaaaaaaaa#3", 2)]
    from doku.werte import schluessel as wschl
    korr = {wschl(ws[1]): "2026-04-03"}
    ws2 = dokument(lesung, "a" * 64, korr)
    assert ws2[1]["wert"] == "2026-04-03" and ws2[1]["geprueft"] and not ws2[1].get("pruefen")
    assert len(dokument(lesung, "a" * 64, {wschl(ws[1]): ""})) == 2  # verworfen


def test_aliase_regeln():
    assert schluessel("FA Musterstadt") == schluessel("Finanzamt Musterstadt") == "finanzamt musterstadt"
    assert schluessel("Müller, Dr. Hans", person=True) == schluessel("Hans Müller", person=True)
    roh = [("Finanzamt Musterstadt", "pdf"), ("FA Musterstadt", "pdf"), ("Finanzamt Musterstat", "pdf"),
           ("Service <service@huk-coburg.de>", "mail"), ("HUK-COBURG", "pdf"),
           ("HUK-Coburg Kundenservice <info@huk-coburg.de>", "mail"),
           ("Allianz Versicherungs-AG", "pdf"), ("Allianz", "pdf"),
           ("Dr. Hans Müller", "pdf"), ("Müller, H.", "pdf"), ("Christina Müller", "pdf"), ("Christine Müller", "pdf"),
           ("martino.selent@gmail.com", "mail"), ("Herrn Martino Selent", "pdf")]
    docs = {str(i): [("absender", n) for n in nennungen(r, t)] for i, (r, t) in enumerate(roh)}
    akteure, zuordnung, vorschlaege = bilden(docs, [])
    finden = {a["name"]: a for a in akteure.values()}
    assert len(finden["Finanzamt Musterstadt"]["aliase"]) == 3
    assert set(finden["HUK-COBURG"]["aliase"]) == {"HUK-COBURG", "HUK-Coburg Kundenservice", "huk-coburg.de"}
    assert finden["Martino Selent"]["art"] == "Person" and len(finden["Martino Selent"]["aliase"]) == 1
    paare = {frozenset(v[:2]) for v in vorschlaege}
    assert frozenset(("allianz", "allianz versicherungs")) in paare
    assert frozenset(("h mueller", "hans mueller")) in paare
    assert frozenset(("christina mueller", "christine mueller")) not in paare
    # Entscheidungen haben Vorrang
    a2, _, v2 = bilden(docs, [("allianz", "allianz versicherungs", "zusammen"),
                              ("h mueller", "hans mueller", "getrennt"),
                              ("finanzamt musterstat", "", "allein")])
    namen = {a["name"]: a for a in a2.values()}
    assert len(namen["Allianz Versicherungs-AG"]["aliase"]) == 2
    assert not v2 or frozenset(("h mueller", "hans mueller")) not in {frozenset(v[:2]) for v in v2}
    assert "Finanzamt Musterstat" in namen and len(namen["Finanzamt Musterstadt"]["aliase"]) == 2


def test_modul2_im_lauf(umgebung):
    cfg, con = umgebung
    z = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert z["m2_werte"] > 0 and z["m2_akteure"] >= 2 and "m2_fehler" not in z
    s = _status(con)
    text = (cfg.ablage / s["brief.pdf"]["md_pfad"]).read_text()
    fm = yaml.safe_load(text.split("---\n")[1])
    assert {"art": "datum", "wert": "2026-03-14"}.items() <= fm["x-doku-werte"][0].items()
    assert any(w["art"] == "kennung" and w["wert"] == "123/456" for w in fm["x-doku-werte"])
    assert fm["x-doku-akteure"][0]["name"] == "Finanzamt Musterstadt"
    assert "\n# Werte\n" in text and text.index("# Werte") < text.index("# Notizen")
    seite = cfg.ablage / "akteure" / "organisationen" / "finanzamt-musterstadt.md"
    assert yaml.safe_load(seite.read_text().split("---\n")[1])["type"] == "Organisation"
    assert "[Akteure](akteure/index.md)" in (cfg.ablage / "index.md").read_text()
    assert okf.pruefen(cfg.ablage) == []

    # Idempotenz: zweiter Lauf rechnet und schreibt nichts
    z2 = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert z2["m2_werte_neu"] == 0 and z2["m2_md_geaendert"] == 0 and z2["m2_akteur_seiten"] == 0

    # Modul 1 schreibt die .md neu (Korrektur) -> Modul 2 ergänzt sie wieder, Notizen bleiben
    md = cfg.ablage / s["brief.pdf"]["md_pfad"]
    md.write_text(md.read_text().replace("# Notizen\n", "# Notizen\n\nMeine Notiz\n"))
    db.korrektur_setzen(con, s["brief.pdf"]["id"], "betreff", "Bescheid 2025")
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    text = (cfg.ablage / _status(con)["brief.pdf"]["md_pfad"]).read_text()
    assert text.count("\n# Werte\n") == 1 and "Meine Notiz" in text and "x-doku-werte" in text
    assert okf.pruefen(cfg.ablage) == []


def test_web_werte_und_aliase(umgebung):
    cfg, con = umgebung
    # Brief mit unklarem Datum -> Prüfen (Modul 2)
    p = cfg.originale / "Inbox" / "unklar.pdf"
    p.write_bytes(_pdf("Stadtwerke Musterstadt · Ring 3 · 12345 Musterstadt\n\nHerrn\nMax Muster\n\n"
                       "Musterstadt, 14.03.2026\nBetreff: Abschlag\nSehr geehrter Herr Muster,\n"
                       "Abschlag ab 03/04/2026: 1,500 EUR.\nStadtwerke"))
    from doku.lauf import sha256
    con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", ("Inbox/unklar.pdf", 1, "x", sha256(p)))
    con.commit()
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    from fastapi.testclient import TestClient
    import doku.web
    web = importlib.reload(doku.web)
    c = TestClient(web.app)
    doc_id = _status(con)["unklar.pdf"]["id"]
    r = c.get("/pruefen?modul=2")
    assert r.status_code == 200 and f"/dok/{doc_id}" in r.text and "Datum nicht eindeutig" in r.text
    r = c.get(f"/dok/{doc_id}")
    assert r.status_code == 200 and "Werte (Modul 2)" in r.text

    con2 = modul2.verbinden(cfg.db_pfad)
    for w in modul2.dok_werte(con2, doc_id):
        if w.get("pruefen"):
            from doku.werte import schluessel as wschl
            c.post(f"/dok/{doc_id}/wert", data={"schluessel": wschl(w), "wert": (w.get("optionen") or ["x"])[0],
                                                "aktion": "setzen" if w.get("optionen") else "verwerfen"})
    assert all(not w.get("pruefen") for w in modul2.dok_werte(con2, doc_id))
    assert f"/dok/{doc_id}" not in c.get("/pruefen?modul=2").text
    text = (cfg.ablage / _status(con)["unklar.pdf"]["md_pfad"]).read_text()
    assert "geprueft: true" in text

    r = c.get("/aliase")
    assert r.status_code == 200 and "Stadtwerke Musterstadt" in r.text
    ids = [r["id"] for r in con2.execute("SELECT id FROM akteure WHERE art='Organisation' ORDER BY id")]
    c.post("/aliase/zusammenfuehren", data={"von": ids[0], "nach": ids[1]})
    assert con2.execute("SELECT COUNT(*) FROM alias_entscheidungen").fetchone()[0] == 1
    assert con2.execute("SELECT COUNT(*) FROM akteure WHERE art='Organisation'").fetchone()[0] == len(ids) - 1
    assert okf.pruefen(cfg.ablage) == []


def test_abtrennen_nach_zusammenfuehren(tmp_path):
    """Abtrennen muss auch wirken, wenn die Schreibweise vorher manuell zusammengeführt wurde;
    der Rest der Gruppe bleibt zusammen, und Beziehungen (Modul 3) zeigen danach auf den neuen Akteur."""
    from doku import modul3
    con = modul3.verbinden(tmp_path / "t.sqlite")
    roh = [("Allianz", "pdf"), ("Allianz Versicherungs-AG", "pdf"), ("Allianz Lebensversicherung", "pdf")]
    nenn = {str(i): [("absender", n) for n in nennungen(r, t)] for i, (r, t) in enumerate(roh)}
    docs = [{"id": d, "typ": "pdf", "felder": {"absender": r}} for d, (r, _) in zip(nenn, roh)]

    def bilden_db():
        akteure, je_dok, _ = modul2.aliase_bilden(con, docs, {})
        return {k: aid for aid, a in akteure.items() for k in a["schluessel"]}

    k1, k2, k3 = "allianz", "allianz versicherungs", "allianz lebensversicherung"
    # Akteure über die Weboberfläche zusammengeführt (je ein Schlüssel beider Seiten)
    modul2.entscheiden(con, k1, k2, "zusammen")
    bilden_db()
    modul2.entscheiden(con, k1, k3, "zusammen")
    z = bilden_db()
    assert z[k1] == z[k2] == z[k3]
    # Beziehung aus Modul 3, Subjekt ist die abgetrennte Schreibweise
    con.execute("INSERT INTO beziehungen (dok, nr, schluessel, subjekt, subjekt_akteur, relation, objekt, status) "
                "VALUES ('0', 1, 'x', 'Allianz', ?, 'gehoert_zu', 'Vertrag 1', 'belegt')", (z[k1],))
    con.commit()

    modul2.entscheiden(con, k1, "", "allein")  # abtrennen
    z = bilden_db()
    assert z[k1] != z[k2] and z[k2] == z[k3]   # abgetrennt, Rest bleibt zusammen
    ents = {(r["a"], r["b"]): r["entscheidung"] for r in con.execute("SELECT * FROM alias_entscheidungen")}
    assert not any(e == "zusammen" and k1 in (a, b) for (a, b), e in ents.items())
    assert modul3.akteure_zuordnen(con, modul3.akteure_laden(con)) == 1
    assert con.execute("SELECT subjekt_akteur FROM beziehungen").fetchone()[0] == z[k1]
    assert bilden_db() == z  # idempotent

    # später wieder zusammengeführt: die jüngere Entscheidung gilt, „allein“ fällt weg
    con.execute("UPDATE alias_entscheidungen SET zeit='2000-01-01' WHERE entscheidung='allein'")
    modul2.entscheiden(con, k1, k2, "zusammen")
    z = bilden_db()
    assert z[k1] == z[k2] == z[k3]
    assert not con.execute("SELECT 1 FROM alias_entscheidungen WHERE entscheidung='allein'").fetchone()


def test_alte_widersprueche_werden_bereinigt(tmp_path):
    """Vor dem Fix gespeichert: „zusammen“ älter als „allein“ – beim nächsten Lauf wird abgetrennt."""
    con = modul2.verbinden(tmp_path / "t.sqlite")
    con.execute("""INSERT INTO akteure VALUES ('organisationen/allianz','Organisation','Allianz','[]','[]',
                   '["allianz","allianz lebensversicherung","allianz versicherungs"]', NULL)""")
    con.executemany("INSERT INTO alias_entscheidungen VALUES (?,?,?,?)", [
        ("allianz", "allianz versicherungs", "zusammen", "2026-12-10T10:00:00+01:00"),
        ("allianz", "allianz lebensversicherung", "zusammen", "2026-12-10T10:00:00+01:00"),
        ("allianz", "", "allein", "2026-12-11T09:22:48+01:00")])
    assert modul2.entscheidungen_bereinigen(con) == 2
    rest = {(r["a"], r["b"]) for r in con.execute("SELECT a, b FROM alias_entscheidungen WHERE entscheidung='zusammen'")}
    assert rest == {("allianz lebensversicherung", "allianz versicherungs")}
    assert modul2.entscheidungen_bereinigen(con) == 0
