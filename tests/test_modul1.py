"""Ende-zu-Ende-Test mit künstlichen Dateien (ohne NAS, ohne echte Daten)."""

import email.message
import email.policy
import importlib
import json
import shutil

import pymupdf
import pytest

from doku import config, db, okf
from doku.lauf import lauf, sha256

BRIEF = """Finanzamt Musterstadt · Hauptstraße 1 · 12345 Musterstadt

Herrn
Max Muster
Beispielweg 2
12345 Musterstadt

Musterstadt, 14.03.2026

Betreff: Einkommensteuerbescheid 2025

Sehr geehrter Herr Muster,
anbei erhalten Sie den Bescheid. Aktenzeichen 123/456. Rechtsbehelfsbelehrung siehe Rückseite.
"""


def _pdf(text: str, als_bild=False) -> bytes:
    doc = pymupdf.open()
    seite = doc.new_page()
    seite.insert_text((50, 60), text, fontsize=11)
    if als_bild:  # Scan simulieren: Seite als Bild ohne Textebene
        pix = seite.get_pixmap(dpi=200)
        doc = pymupdf.open()
        doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=pix)
    return doc.tobytes()


def _mail(betreff, anhang: bytes | None = None, werbung=False) -> bytes:
    m = email.message.EmailMessage()
    m["From"] = "Service <service@huk.example>"
    m["To"] = "max@example.org"
    m["Subject"] = betreff
    m["Date"] = "Sat, 02 May 2026 08:14:00 +0200"
    m["Message-ID"] = f"<{abs(hash(betreff))}@huk.example>"
    if werbung:
        m["List-Unsubscribe"] = "<mailto:weg@example.org>"
    m.set_content("Guten Tag,\nanbei Ihre Beitragsrechnung zum Versicherungsschein.\n")
    if anhang is not None:
        m.add_attachment(anhang, maintype="application", subtype="pdf", filename="Beitragsrechnung.pdf")
    return m.as_bytes()


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    monkeypatch.setenv("DOKU_HOME", str(tmp_path))
    cfg = config.laden()
    dateien = {
        "brief.pdf": _pdf(BRIEF),
        "scan.pdf": _pdf(BRIEF.replace("2025", "2024"), als_bild=True),
        "beitrag.eml": _mail("Ihre Beitragsrechnung 2026", _pdf("Beitragsrechnung 2026\nVersicherungsschein 99")),
        "kaputt-anhang.eml": _mail("Rechnung mit kaputtem Anhang", b"%PDF-1.4 kaputt"),
        "newsletter.eml": _mail("Angebote der Woche", werbung=True),
        "foto.jpg": b"\xff\xd8\xff\xe0 kein pdf",
        "leer.pdf": b"",
    }
    con = db.verbinden(cfg.db_pfad)
    for name, daten in dateien.items():
        p = cfg.originale / "Inbox" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(daten)
        con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)",
                    (f"Inbox/{name}", len(daten), "2026-12-01T00:00:00", sha256(p)))
    con.commit()
    return cfg, con


def _status(con):
    return {r["nas_pfad"].split("/")[-1]: dict(r) for r in con.execute("SELECT * FROM dokumente")}


def test_lauf_ende_zu_ende(umgebung):
    cfg, con = umgebung
    z = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert z["fehler"] == 0 and z["verarbeitet"] == 7
    s = _status(con)
    assert s["brief.pdf"]["status"] == "fertig"
    assert json.loads(s["brief.pdf"]["felder"])["thema"] == "Behörden"
    assert json.loads(s["scan.pdf"]["felder"])["datum"] == "2026-03-14"  # per OCR gelesen
    assert s["beitrag.eml"]["status"] == "fertig"
    assert "attachment_failed" in s["kaputt-anhang.eml"]["fehler"]
    assert s["newsletter.eml"]["status"] == "ignoriert" and s["newsletter.eml"]["md_pfad"] is None
    assert s["foto.jpg"]["fehler"] == "unsupported" and s["foto.jpg"]["md_pfad"] is None
    assert s["leer.pdf"]["fehler"] == "empty"

    brief = (cfg.ablage / s["brief.pdf"]["md_pfad"]).read_text()
    assert brief.startswith("---\ntype: Brief\n") and "x-doku-id: " + s["brief.pdf"]["id"] in brief
    assert (cfg.ablage / "2026" / "Behörden" / "Übersicht.md").exists()
    assert okf.pruefen(cfg.ablage) == []
    assert z["okf_probleme"] == 0

    # Idempotenz: zweiter Lauf tut nichts
    assert lauf(cfg, ohne_nas=True, log=lambda *_: None)["verarbeitet"] == 0


def test_notizen_bleiben_und_themenwechsel(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    d = _status(con)["brief.pdf"]
    md = cfg.ablage / d["md_pfad"]
    md.write_text(md.read_text().replace("# Notizen\n", "# Notizen\n\nMeine Notiz\n")
                  .replace("type: Brief\n", "type: Brief\nmein-schluessel: 1\n"))
    db.korrektur_setzen(con, d["id"], "thema", "Finanzen")
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    neu = cfg.ablage / _status(con)["brief.pdf"]["md_pfad"]
    assert "/Finanzen/" in str(neu) and not md.exists()
    text = neu.read_text()
    assert "Meine Notiz" in text and "mein-schluessel: 1" in text
    assert "**Thema geändert**" in (cfg.ablage / "log.md").read_text()
    assert okf.pruefen(cfg.ablage) == []


def test_web_pruefen_und_anhang_ersetzen(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    from fastapi.testclient import TestClient
    import doku.web
    web = importlib.reload(doku.web)
    c = TestClient(web.app)
    assert c.get("/").status_code == 200
    r = c.get("/pruefen")
    assert r.status_code == 200 and "Rechnung mit kaputtem Anhang" in r.text

    mail_id = _status(con)["kaputt-anhang.eml"]["id"]
    assert "Hochladen" in c.get(f"/dok/{mail_id}").text
    r = c.post(f"/dok/{mail_id}/anhang/1", files={"datei": ("neu.pdf", _pdf("Rechnung 2026\nBetrag 12,00 EUR"))})
    assert r.status_code == 200
    d = db.dok(con, mail_id)
    assert "attachment_failed" not in (d["fehler"] or "")
    text = (cfg.ablage / d["md_pfad"]).read_text()
    assert "status: nachbearbeitet" in text and "nacharbeit/" in text
    assert okf.pruefen(cfg.ablage) == []

    # mehrere Dokumente auf einmal einem Thema zuweisen
    ids = [d["id"] for d in _status(con).values() if d["md_pfad"]]
    c.post("/pruefen/thema", data={"ids": ids, "thema": "Verträge"})
    assert {json.loads(d["felder"])["thema"] for d in _status(con).values() if d["md_pfad"]} == {"Verträge"}

    # Öffnen: Original und .md direkt aus Liste und Detailseite
    assert f'/original/{mail_id}' in c.get("/").text
    offen = [d["id"] for d in web._liste("pruefen")]
    assert offen and all(f'/dok/{i}/loeschen' in c.get("/pruefen").text for i in offen)
    assert f'/md/{mail_id}' in c.get(f"/dok/{mail_id}").text
    r = c.get(f"/md/{mail_id}")
    assert r.status_code == 200 and r.text == (cfg.ablage / db.dok(con, mail_id)["md_pfad"]).read_text()
    assert c.get("/md/gibtsnicht").status_code == 404

    # Löschen sperrt den Hash, andere Dokumente bleiben unberührt, zurück zur Liste mit Filter
    andere = {d["id"]: d["md_pfad"] for d in _status(con).values() if d["md_pfad"] and d["id"] != mail_id}
    r = c.post(f"/dok/{mail_id}/loeschen", data={"zurueck": "/pruefen?modul=1"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/pruefen?modul=1"
    assert all(db.dok(con, i)["md_pfad"] == m and (cfg.ablage / m).exists() for i, m in andere.items())
    assert c.get(f"/md/{mail_id}").status_code == 404
    assert c.post(f"/dok/{mail_id}/loeschen", data={"zurueck": "//boese.de"},
                  follow_redirects=False).headers["location"] == "/pruefen"
    assert db.dok(con, mail_id)["status"] == "geloescht"
    assert not (cfg.nacharbeit / mail_id).exists()
    assert okf.pruefen(cfg.ablage) == []


def test_thema_regeln():
    from doku.felder import thema
    themen = {"Finanzen": {"stichwoerter": ["Kontoauszug"], "absender": ["ING", "Bank"]},
              "Verträge": {"stichwoerter": ["Rechnung"], "absender": []}}
    assert thema(themen, "Marketing GmbH", "Text") == "Unsortiert"  # "ING" nur als ganzes Wort
    assert thema(themen, "ING", "Text") == "Finanzen"
    assert thema(themen, "Volksbank Musterstadt", "Text") == "Finanzen"  # längere Wörter auch als Wortteil
    # Stichwort im Betreff zählt mehr als im Text
    assert thema(themen, "", "Kontoauszug\nRechnung", betreff="Ihre Rechnung") == "Verträge"
    assert thema(themen, "", "Kontoauszug\nRechnung") == "Unsortiert"


def test_betreff_regeln():
    from doku.felder import brief_felder
    assert brief_felder("Firma\nBetreﬀ: Ihre Anfrage\nText", "x.pdf")[0]["betreff"] == "Ihre Anfrage"
    assert brief_felder("Firma\nBETRIFFT: Kündigung\nText", "x.pdf")[0]["betreff"] == "Kündigung"
    f, pruefen = brief_felder("Firma\nBetrag: 12,00 EUR\nText ohne Anrede", "x.pdf")
    assert "betreff" in pruefen
    # Referenzzeile direkt vor der Anrede wird übersprungen
    text = "Firma\nNachzahlung für 2025\nKundennummer: 4711\nSehr geehrter Herr Muster,\nText"
    assert brief_felder(text, "x.pdf")[0]["betreff"] == "Nachzahlung für 2025"
    assert brief_felder("Firma\n14.03.2026\nIhre Rechnung Nr. 815\nText", "x.pdf")[0]["betreff"] == "Ihre Rechnung Nr. 815"


def test_mail_anhaenge_bild_office_leer(tmp_path, monkeypatch):
    from doku import mail
    monkeypatch.setenv("DOKU_HOME", str(tmp_path))
    cfg = config.laden()
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@example.org", "b@example.org", "Anhänge"
    m["Date"], m["Message-ID"] = "Sat, 02 May 2026 08:14:00 +0200", "<x1@example.org>"
    m.set_content("Text")
    scan = pymupdf.open(stream=_pdf(BRIEF, als_bild=True))[0].get_pixmap(dpi=150).tobytes("png")
    m.add_attachment(scan, maintype="image", subtype="png", filename="scan.png")
    m.add_attachment(b"<p>Hallo <b>Welt</b> aus HTML</p>", maintype="text", subtype="html", filename="info.html")
    m.add_attachment(b"", maintype="application", subtype="pdf", filename="leer.pdf")
    m.add_attachment(b"PK\x03\x04", maintype="application", subtype="zip", filename="x.zip")
    erg = mail.lesen(m.as_bytes(), cfg)
    status = {a["name"]: a["status"] for a in erg["anhaenge"]}
    assert status == {"scan.png": "ok", "info.html": "ok", "leer.pdf": "fehlt", "x.zip": "nur_aufgefuehrt"}
    bild = erg["anhaenge"][0]["seiten"][0]
    assert bild["qualitaet"] == "ocr" and "Einkommensteuerbescheid" in bild["text"]
    assert "Welt" in erg["anhaenge"][1]["seiten"][0]["text"]
    assert "attachment_missing" in erg["fehler"] and "attachment_failed" not in erg["fehler"]


def test_neu_exportierte_mail_ersetzt_alte(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    alt_id = _status(con)["kaputt-anhang.eml"]["id"]
    db.korrektur_setzen(con, alt_id, "thema", "Finanzen")
    # dieselbe Mail (gleiche Message-ID) noch einmal, jetzt mit lesbarem Anhang
    neu = _mail("Rechnung mit kaputtem Anhang", _pdf("Rechnung 2026\nBetrag 12,00 EUR"))
    p = cfg.originale / "Inbox" / "neu-export.eml"
    p.write_bytes(neu)
    con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", ("Inbox/neu-export.eml", len(neu), "2026-12-02T00:00:00", sha256(p)))
    con.commit()
    z = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert z["ersetzt"] >= 1
    s = _status(con)
    assert s["kaputt-anhang.eml"]["status"] == "ersetzt" and s["kaputt-anhang.eml"]["md_pfad"] is None
    behalten = s["neu-export.eml"]
    assert "Inbox/kaputt-anhang.eml" in json.loads(behalten["dubletten"])
    assert json.loads(behalten["felder"])["thema"] == "Finanzen"  # Korrektur ist mitgewandert
    assert "attachment" not in (behalten["fehler"] or "")
    assert okf.pruefen(cfg.ablage) == []


def test_datum_nie_in_der_zukunft():
    from datetime import date
    from doku.felder import brief_felder, datum_schreiben
    heute = date(2026, 12, 11)
    # Beitrag ab nächstem Jahr: der Beginn ist nicht das Datum des Schreibens
    kopf = "HUK Versicherung\nMusterstadt, 20.11.2026\nIhr Beitrag ab 01.01.2027\nBitte zahlen bis 15.12.2026"
    assert datum_schreiben(kopf, heute) == (date(2026, 11, 20), False)
    # ohne markiertes Datum: das Zukunftsdatum wird verworfen, aber Prüfen
    assert datum_schreiben("Firma\n03.11.2026 Text\nNeuer Tarif 01.02.2027 Text", heute) == (date(2026, 11, 3), True)
    # Fristen zählen erst, wenn sonst nichts da ist
    assert datum_schreiben("Firma\nZahlbar bis 30.11.2026\nRechnungsdatum: 02.11.2026", heute)[0] == date(2026, 11, 2)
    assert datum_schreiben("Firma\nFällig am 30.11.2026", heute) == (date(2026, 11, 30), True)
    # Änderungszeit der Datei ist die Grenze: ein Schreiben ist nicht jünger als sein Scan
    f, pruefen = brief_felder("Firma\nText 05.10.2026 und 20.10.2026", "x.pdf", stand=date(2026, 10, 10))
    assert f["datum"] == "2026-10-05" and "datum" in pruefen
    # Änderungszeit unbrauchbar (älter als alle Daten) -> Datum trotzdem, aber Prüfen
    f, pruefen = brief_felder("Firma\nKiel, den 05.10.2026", "x.pdf", stand=date(2001, 1, 1))
    assert f["datum"] == "2026-10-05" and "datum" in pruefen
    f, pruefen = brief_felder("Firma\nKiel, den 05.10.2026", "x.pdf", stand=date(2026, 10, 7))
    assert f["datum"] == "2026-10-05" and "datum" not in pruefen


def test_korrigiertes_zukunftsdatum_kommt_nach_pruefen(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    d = con.execute("SELECT id FROM dokumente WHERE status='fertig' OR status='pruefen' LIMIT 1").fetchone()
    db.korrektur_setzen(con, d["id"], "datum", "2099-01-01")
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    dd = db.dok(con, d["id"])
    assert dd["felder"]["datum"] == "2099-01-01" and "datum" in dd["pruefen"] and dd["status"] == "pruefen"
    # Weboberfläche: Zukunftsdatum speichern geht (Termin), falsches Format führt zurück mit Hinweis
    from fastapi.testclient import TestClient
    from doku import web
    importlib.reload(web)
    c = TestClient(web.app)
    felder = {"absender": "A", "empfaenger": "B", "betreff": "C", "thema": dd["felder"]["thema"]}
    r = c.post(f"/dok/{d['id']}/felder", data={**felder, "datum": "2027-01-12"}, follow_redirects=False)
    assert r.status_code == 303 and "fehler" not in r.headers["location"]
    dd = db.dok(con, d["id"])  # von Hand gespeichertes Zukunftsdatum gilt als bestätigt
    assert dd["felder"]["datum"] == "2027-01-12" and "datum" not in dd["pruefen"]
    r = c.post(f"/dok/{d['id']}/felder", data={**felder, "datum": "12.01.2026"}, follow_redirects=False)
    assert r.headers["location"].endswith("?fehler=datum")
    assert "JJJJ-MM-TT eingeben" in c.get(r.headers["location"]).text
    c.post(f"/dok/{d['id']}/felder", data={**felder, "datum": "2026-01-12"})
    assert db.dok(con, d["id"])["felder"]["datum"] == "2026-01-12"
    c.post(f"/dok/{d['id']}/geprueft")
    assert db.dok(con, d["id"])["status"] == "fertig"


def test_leerer_anhang_wird_vom_nas_ergaenzt(umgebung):
    """Samsung-Mail speichert Anhänge mit 0 Byte, aber mit Größe; der Tagesbuddy legt sie einzeln ab."""
    cfg, con = umgebung
    inhalt = _pdf("Beitragsrechnung 2026\nVersicherungsschein 4711")
    m = email.message_from_bytes(_mail("Samsung-Export ohne Anhang", b""), policy=email.policy.default)
    for teil in m.iter_attachments():
        teil.set_param("size", str(len(inhalt) + 300), header="content-disposition")
    leer = m.as_bytes()
    for name, daten in {"samsung.eml": leer, "zweiter-anhang.eml": leer}.items():
        p = cfg.originale / "Inbox" / name
        p.write_bytes(daten if name == "samsung.eml" else daten.replace(b"Samsung-Export", b"Andere Mail"))
        con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", (f"Inbox/{name}", p.stat().st_size, "2026-12-01T00:00:00", sha256(p)))
    con.commit()
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert "attachment_missing" in _status(con)["samsung.eml"]["fehler"]

    # gleicher Name, aber deutlich andere Größe: keine Zuordnung
    falsch = cfg.originale / "Inbox" / "Beitragsrechnung.pdf"
    falsch.write_bytes(_pdf("Ganz anderes Dokument") + b"\n" * 5000)
    con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", ("Inbox/Beitragsrechnung.pdf", falsch.stat().st_size, "x", sha256(falsch)))
    # Tagesbuddy-Name mit passender Größe
    p = cfg.originale / "Inbox" / "2026-05-02 HUK – Samsung-Export – Anhang Beitragsrechnung.pdf"
    p.write_bytes(inhalt)
    con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", (f"Inbox/{p.name}", len(inhalt), "x", sha256(p)))
    con.commit()
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    s = _status(con)
    for name in ("samsung.eml", "zweiter-anhang.eml"):
        assert "attachment" not in (s[name]["fehler"] or "")
        md = (cfg.ablage / s[name]["md_pfad"]).read_text(encoding="utf-8")
        assert "Versicherungsschein 4711" in md and "vom NAS ergänzt" in md
    lesung = json.loads((cfg.arbeit / "lesung" / f"{s['samsung.eml']['id']}.json").read_text(encoding="utf-8"))
    assert lesung["anhaenge"][0]["status"] == "vom_nas" and lesung["anhaenge"][0]["quelle"].endswith("Beitragsrechnung.pdf")
    assert "Anhang" in lesung["anhaenge"][0]["quelle"]
    assert okf.pruefen(cfg.ablage) == []
    # dritter Lauf: nichts mehr zu tun
    assert lauf(cfg, ohne_nas=True, log=lambda *_: None)["verarbeitet"] == 0


def test_liste_fehlender_anhaenge(umgebung):
    from doku.lauf import fehlende_anhaenge
    cfg, con = umgebung
    p = cfg.originale / "Inbox" / "leer-anhang.eml"
    p.write_bytes(_mail("Mail mit leerem Anhang", b""))
    con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", ("Inbox/leer-anhang.eml", p.stat().st_size, "x", sha256(p)))
    con.commit()
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    liste = fehlende_anhaenge(cfg, con)
    assert [(x["anhang"], x["mail"]) for x in liste] == [("Beitragsrechnung.pdf", "Inbox/leer-anhang.eml")]


def test_geprueftes_bleibt_aus_pruefen_auch_nach_neulauf(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    from fastapi.testclient import TestClient
    import doku.web
    web = importlib.reload(doku.web)
    c = TestClient(web.app)
    s = _status(con)
    mail_id, brief_id = s["kaputt-anhang.eml"]["id"], s["scan.pdf"]["id"]
    # offene Beziehung (Modul 3) hält ein Dokument sonst in „Prüfen“
    con.execute("INSERT OR REPLACE INTO bez_stand (dok, status) VALUES (?, 'fehler')", (brief_id,))
    con.commit()
    assert {mail_id, brief_id} <= {d["id"] for d in web._liste("pruefen")}

    c.post(f"/dok/{mail_id}/felder", data={"absender": "HUK", "betreff": "Rechnung", "thema": "Finanzen"})
    c.post(f"/dok/{brief_id}/geprueft")
    offen = {d["id"] for d in web._liste("pruefen")}
    assert mail_id not in offen and brief_id not in offen

    # Neulauf mit neuem Lesen (setzt verified_at zurück): bleibt trotzdem draußen
    for p in (cfg.arbeit / "lesung").glob("*.json"):
        p.unlink()
    con.execute("UPDATE dokumente SET version=0")
    con.commit()
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    assert db.dok(con, brief_id)["verified_at"] is None
    offen = {d["id"] for d in web._liste("pruefen")}
    assert mail_id not in offen and brief_id not in offen


def test_pdf_mit_gleichem_inhalt_ist_dublette(umgebung):
    cfg, con = umgebung
    lauf(cfg, ohne_nas=True, log=lambda *_: None)
    text = "Beitragsrechnung 2026\nVersicherungsschein 99\n" + "Beitrag fuer das Jahr 2026 zahlbar monatlich.\n" * 8
    neu = {
        # Anhang einer Mail, einzeln abgelegt und neu gespeichert (andere Bytes, gleicher Text)
        "mail-anhang.eml": _mail("Ihre Beitragsrechnung mit Text", _pdf(text)),
        "einzeln-neu-gespeichert.pdf": _pdf(text) + b"\n% neu gespeichert\n",
        # zwei Briefe mit gleichem Text, einer davon eine kaputte Kopie
        "brief-a.pdf": _pdf(BRIEF + "\n" + "Weitere Hinweise stehen in der Anlage.\n" * 6),
        "brief-b.pdf": _pdf(BRIEF + "\n" + "Weitere Hinweise stehen in der Anlage.\n" * 6) + b"\n%Kopie\n",
    }
    for name, daten in neu.items():
        p = cfg.originale / "Inbox" / name
        p.write_bytes(daten)
        con.execute("INSERT INTO dateien VALUES (?,?,?,?,0)", (f"Inbox/{name}", len(daten), "2026-12-02T00:00:00", sha256(p)))
    con.commit()
    z = lauf(cfg, ohne_nas=True, log=lambda *_: None)
    s = _status(con)
    assert z["ersetzt"] == 2
    assert s["einzeln-neu-gespeichert.pdf"]["status"] == "ersetzt" and s["einzeln-neu-gespeichert.pdf"]["md_pfad"] is None
    assert "Inbox/einzeln-neu-gespeichert.pdf" in json.loads(s["mail-anhang.eml"]["dubletten"])
    assert sorted(s[n]["status"] for n in ("brief-a.pdf", "brief-b.pdf")) == ["ersetzt", "fertig"]
    # Serien-Mails mit gleichem Text bleiben einzeln, ebenso Briefe mit anderem Text
    assert s["beitrag.eml"]["status"] == "fertig" and s["brief.pdf"]["status"] == "fertig"
    # ein zweiter Lauf ändert nichts mehr
    assert lauf(cfg, ohne_nas=True, log=lambda *_: None)["ersetzt"] == 0
    assert okf.pruefen(cfg.ablage) == []


def test_nas_holen_mit_semikolon_im_namen(tmp_path, monkeypatch):
    """smbclient -c trennt an „;“ auch in Anführungszeichen: get geht deshalb über stdin."""
    import subprocess
    from pathlib import Path
    from doku import nas
    auth = tmp_path / "auth"
    auth.write_text("x")
    aufrufe = []

    def run(args, input=None, **kw):
        aufrufe.append((args, input))
        ziel = input.split('" "')[1].rstrip('"\n')
        Path(ziel).write_bytes(b"mail")
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(nas.subprocess, "run", run)
    cfg = {"nas": {"server": "nas", "freigabe": "share", "auth": str(auth)}}
    ziel = tmp_path / "out" / "FW Vorstellung; AR.eml"
    nas.holen(cfg, "FW Vorstellung; AR.eml", ziel, "inbox_1")
    args, eingabe = aufrufe[0]
    assert "-c" not in args and "; AR.eml" in eingabe and ziel.read_bytes() == b"mail"
