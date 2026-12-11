"""Stammdaten (Wissensmanifest): Format, Modul 2, Modul 3a, Graph und Reiter „Einstellungen“ (künstliche Daten)."""

import importlib
import tomllib

import pytest

from doku import beziehungen as bez
from doku import graph, modul2, modul3, okf, stammdaten
from doku.aliase import bilden, nennungen
from doku.lauf import lauf

from test_modul1 import umgebung  # noqa: F401 (Fixture)

ROH = [
    {"art": "Person", "name": "Max Muster", "bezug": "ich", "schreibweisen": ["max@web.de", "M. Muster"]},
    {"art": "Person", "name": "Erika Muster", "bezug": "Ehefrau", "gehoert_zu": "max-muster"},
    {"art": "Fahrzeug", "name": "VW Golf", "bezug": "Auto", "gehoert_zu": "max-muster", "kennungen": ["M-AB 1234"]},
    {"art": "Vertrag", "name": "Kfz-Versicherung", "bezug": "Kfz-Versicherung", "gehoert_zu": "vw-golf",
     "organisation": "HUK", "kennungen": ["VS 123 456 789"]},
]


def test_format_und_pruefung(tmp_path, monkeypatch):
    monkeypatch.setenv("DOKU_HOME", str(tmp_path))
    from doku import config
    cfg = config.laden()
    assert stammdaten.laden(cfg) == []
    e = stammdaten.speichern(cfg, ROH)
    assert [x["id"] for x in e] == ["max-muster", "erika-muster", "vw-golf", "kfz-versicherung"]
    text = stammdaten.pfad(cfg).read_text()
    assert tomllib.loads(text)["eintrag"][2]["kennungen"] == ["M-AB 1234"]
    assert stammdaten.laden(cfg) == e
    with pytest.raises(stammdaten.StammdatenFehler, match="gibt es nicht"):
        stammdaten.pruefen([{"art": "Person", "name": "A", "gehoert_zu": "b"}])
    with pytest.raises(stammdaten.StammdatenFehler, match="doppelt"):
        stammdaten.pruefen([{"art": "Person", "name": "A"}, {"art": "Ort", "name": "a"}])
    with pytest.raises(stammdaten.StammdatenFehler, match="Art"):
        stammdaten.pruefen([{"art": "Haustier", "name": "Bello"}])
    # Textfelder aus dem Formular: eine Schreibweise je Zeile
    assert stammdaten.pruefen([{"art": "Ort", "name": "Wohnung", "schreibweisen": "Weg 2\n\n Weg  2 \nWeg 2a"}])[0][
        "schreibweisen"] == ["Weg 2", "Weg 2a"]
    assert stammdaten.kennung_norm("m-ab 1234") == "MAB1234"


def test_aliase_mit_stammdaten():
    e = stammdaten.pruefen(ROH)
    roh = [("Max Muster", "pdf"), ("max@web.de", "mail"), ("Muster, M.", "pdf"), ("Erika Muster", "pdf"),
           ("Finanzamt Musterstadt", "pdf")]
    nenn = {str(i): [("empfaenger", n) for n in nennungen(r, t)] for i, (r, t) in enumerate(roh)}
    ohne, z0, _ = bilden(nenn, [])
    assert z0["max@web.de"] != z0["max muster"]  # ohne Stammdaten getrennt
    akteure, z, _ = bilden(nenn, [("erika muster", "max muster", "zusammen"), ("m max muster", "", "allein")],
                           stamm=e)
    # Mail-Adresse und Schreibweise gehören fest zu „ich“; Name und ID aus den Stammdaten
    assert z["max@web.de"] == z["max muster"] == z["m muster"] == "personen/max-muster"
    assert akteure["personen/max-muster"]["name"] == "Max Muster"
    assert akteure["personen/max-muster"]["eintrag"] == "max-muster"
    # zwei Einträge werden nie zusammengelegt, auch nicht durch eine Entscheidung
    assert z["erika muster"] == "personen/erika-muster"
    # Orte, Fahrzeuge, Verträge sind eigene Akteure, auch ohne Dokument
    assert akteure["fahrzeuge/vw-golf"]["art"] == "Fahrzeug"
    assert akteure["vertraege/kfz-versicherung"]["art"] == "Vertrag"
    assert z["finanzamt musterstadt"].startswith("organisationen/")


def test_kennungen_abgleichen():
    kenn = modul2.stamm_kennungen(stammdaten.pruefen(ROH))
    ws = [{"art": "kennung", "wert": "VS123456789"}, {"art": "kennung", "wert": "VS123456780"},
          {"art": "kennung", "wert": "4711"}, {"art": "kennung", "wert": "VS123456780", "geprueft": True}]
    modul2.stamm_abgleichen(ws, kenn)
    assert ws[0]["stamm"] == "kfz-versicherung" and not ws[0].get("pruefen")
    assert ws[1]["pruefen"] and ws[1]["grund"] == "weicht von den Stammdaten ab" and ws[1]["optionen"] == [
        "VS 123 456 789"]
    assert not ws[2].get("pruefen") and not ws[3].get("pruefen")


def test_beziehungen_zuordnen():
    akteure = {
        "personen/max-muster": {"art": "Person", "name": "Max Muster", "aliase": [], "stamm": {"woerter": []}},
        "personen/erika-muster": {"art": "Person", "name": "Erika Muster", "aliase": [],
                                  "stamm": {"woerter": stammdaten.bezugswoerter({"bezug": "Ehefrau"}),
                                            "gehoert_zu": "personen/max-muster"}},
        "fahrzeuge/vw-golf": {"art": "Fahrzeug", "name": "VW Golf", "aliase": [],
                              "stamm": {"kennungen": ["MAB1234"], "gehoert_zu": "personen/max-muster"}},
        "personen/otto": {"art": "Person", "name": "Otto Nachbar", "aliase": []},
    }
    idx = bez.akteur_index(akteure)
    assert bez.akteur_von("meine Frau", idx) == "personen/erika-muster"
    assert bez.akteur_von("Pkw mit dem Kennzeichen M-AB 1234", idx) == "fahrzeuge/vw-golf"
    assert bez.akteur_von("Kennzeichen M-AB 12", idx) is None
    b = {"relation": "gehoert_zu", "subjekt_akteur": "fahrzeuge/vw-golf", "objekt_akteur": "personen/otto"}
    assert bez.stamm_konflikt(b, akteure)
    assert not bez.stamm_konflikt(b | {"objekt_akteur": "personen/max-muster"}, akteure)
    assert not bez.stamm_konflikt(b | {"relation": "sendet_an"}, akteure)


def test_lauf_und_einstellungen(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    con = modul3.verbinden(cfg.db_pfad)
    vorher = modul3.veraltet(cfg, con)
    assert vorher == 0  # ohne Stammdaten bleibt jeder Prompt wie er war

    from fastapi.testclient import TestClient

    from doku import web
    importlib.reload(web)
    c = TestClient(web.app)
    assert "Stammdaten" in c.get("/einstellungen").text
    r = c.post("/einstellungen/eintrag", data={"art": "Person", "name": "Max Muster", "bezug": "ich",
                                               "schreibweisen": "Herrn Max Muster"}, follow_redirects=False)
    assert r.status_code == 303 and "gespeichert=1" in r.headers["location"]
    n = con.execute("SELECT COUNT(DISTINCT dok) FROM dok_akteure WHERE akteur='personen/max-muster'").fetchone()[0]
    assert n >= 1
    assert con.execute("SELECT stamm FROM akteure WHERE id='personen/max-muster'").fetchone()[0]
    # Vertrag über das Aktenzeichen im Brief: Dokumente werden verknüpft, Modul 3a muss sie neu auswerten
    r = c.post("/einstellungen/eintrag", data={"art": "Vertrag", "name": "Steuerakte", "bezug": "Steuer",
                                               "gehoert_zu": "max-muster", "kennungen": "123/456"},
               follow_redirects=False)
    assert "veraltet=0" not in r.headers["location"]
    assert con.execute("SELECT COUNT(*) FROM dok_akteure WHERE rolle='betrifft' AND akteur='vertraege/steuerakte'"
                       ).fetchone()[0] >= 1
    seite = (cfg.ablage / "akteure" / "vertraege" / "steuerakte.md").read_text()
    assert "Gehört zu: [Max Muster]" in seite and "über Kennung" in seite
    assert okf.pruefen(cfg.ablage) == []
    # Graph: Basis-Knoten und feste Linie
    d = graph.daten(con)
    assert any(k["relation"] == "stamm" and k["from"] == "a:vertraege/steuerakte" for k in d["kanten"])
    assert not any(k["relation"] == "stamm" for k in graph.daten(con, stamm=False)["kanten"])
    # ändern (auch mit Verweis auf einen anderen Eintrag), Fehler, löschen
    r = c.post("/einstellungen/eintrag", data={"alt_id": "steuerakte", "art": "Vertrag", "name": "Steuerakte",
                                               "gehoert_zu": "max-muster", "kennungen": "123/456"},
               follow_redirects=False)
    assert r.status_code == 303
    r = c.post("/einstellungen/eintrag", data={"alt_id": "steuerakte", "art": "Vertrag", "name": "Steuerakte",
                                               "gehoert_zu": "gibt-es-nicht"})
    assert "gibt es nicht" in r.text
    r = c.post("/einstellungen/text", data={"text": "[[eintrag]\nname="})
    assert "Kein gültiges TOML" in r.text
    c.post("/einstellungen/loeschen", data={"id": "max-muster"})
    e = stammdaten.laden(cfg)
    assert [x["id"] for x in e] == ["steuerakte"] and e[0]["gehoert_zu"] == ""
    c.post("/einstellungen/loeschen", data={"id": "steuerakte"})
    assert modul3.veraltet(cfg, con) == 0  # ohne Stammdaten wieder der alte Prompt
    assert okf.pruefen(cfg.ablage) == []
