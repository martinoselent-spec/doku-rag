"""Befehle: doku lauf | doku anhaenge-fehlen | doku entscheidungen-reparieren | doku werte | doku index | doku wiki | doku suche | doku okf | doku web"""

import argparse
import json
import sys

from . import config, db, nas


def main():
    ap = argparse.ArgumentParser(prog="doku")
    sub = ap.add_subparsers(dest="befehl", required=True)
    l = sub.add_parser("lauf", help="alle Stufen einmal durchlaufen")
    l.add_argument("--ordner", help="anderer Quellordner auf der Freigabe (Standard aus config.toml)")
    l.add_argument("--muster", help="nur Dateien, deren Pfad auf dieses Muster passt, z. B. '*.eml'")
    l.add_argument("--limit", type=int, help="höchstens so viele Dateien spiegeln (Probelauf)")
    l.add_argument("--ohne-nas", action="store_true", help="nicht spiegeln, nur Vorhandenes verarbeiten")
    l.add_argument("--index", choices=["alles", "chunks", "nein"], default="alles",
                   help="Modul 3a: alles (Standard), nur Chunks/Embeddings ohne LLM, oder gar nicht")
    sub.add_parser("werte", help="nur Modul 2: Normalisierung und Aliase")
    i = sub.add_parser("index", help="nur Modul 3a: Chunks, Embeddings, Beziehungen mit Beleg")
    i.add_argument("--limit", type=int, help="nur die ersten N Dokumente (feste Stichprobe)")
    i.add_argument("--nur", choices=["chunks", "beziehungen"], help="nur diese Phase")
    s = sub.add_parser("suche", help="Hybridsuche (Vektor + Volltext) über die Chunks")
    s.add_argument("frage")
    s.add_argument("--top", type=int)
    s.add_argument("--absender", help="nur/zuerst Dokumente dieses Absenders (sonst aus der Frage erkannt)")
    wk = sub.add_parser("wiki", help="Modul 3b: Themen-Wiki je Thema und Jahr (starkes Modell, Stapel)")
    wk.add_argument("--plan", action="store_true", help="nur Seitenplan ausgeben (Anzahlen, ohne LLM)")
    wk.add_argument("--thema", action="append", help="nur dieses Thema (mehrfach möglich)")
    wk.add_argument("--jahr", action="append", help="nur dieses Jahr (mehrfach möglich)")
    wk.add_argument("--limit", type=int, help="höchstens so viele Seiten mit LLM-Arbeit")
    wk.add_argument("--neu", action="store_true", help="ausgewählte Seiten ganz neu erzeugen")
    wk.add_argument("--schreiben", action="store_true", help="nur Seiten aus den Rohfassungen neu schreiben, ohne LLM")
    wk.add_argument("--prompt", action="store_true", help="Prompt der ersten --thema/--jahr-Seite nach arbeit/wiki/")
    wk.add_argument("--modell", help="anderes Modell als in config.toml [wiki] (z. B. für den Modellvergleich)")
    wk.add_argument("--url", help="anderer OpenAI-kompatibler Endpunkt als in config.toml [wiki]")
    sub.add_parser("okf", help="Ablage mit dem OKF-Prüfer prüfen")
    er = sub.add_parser("entscheidungen-reparieren",
                        help="Beziehungs-Entscheidungen nach einem Neulauf wieder zuordnen (ohne LLM)")
    er.add_argument("--sicherung", nargs="*", default=None,
                    help="doku.sqlite aus Sicherungen (Standard: alle sicherung-*/doku.sqlite, neueste zuerst)")
    sub.add_parser("anhaenge-fehlen", help="Mail-Anhänge, die in der Mail-Datei leer sind (Tabelle, tabgetrennt)")
    w = sub.add_parser("web", help="Weboberfläche starten")
    w.add_argument("--port", type=int)
    a = ap.parse_args()
    cfg = config.laden()

    if a.befehl == "lauf":
        from .lauf import lauf
        try:
            lauf(cfg, a.ordner, a.muster, a.limit, a.ohne_nas,
                 phasen={"alles": ("chunks", "beziehungen"), "chunks": ("chunks",), "nein": ()}[a.index])
        except nas.NasFehler as e:
            print(f"NAS nicht erreichbar, Lauf abgebrochen: {e}", file=sys.stderr)
            sys.exit(2)
    elif a.befehl == "werte":
        from .lauf import indizes_neu
        from .modul2 import lauf as modul2_lauf
        modul2_lauf(cfg)
        from .modul3 import md_aktualisieren
        md_aktualisieren(cfg)
        indizes_neu(cfg, db.verbinden(cfg.db_pfad))
    elif a.befehl == "index":
        from .modul3 import lauf as modul3_lauf
        try:
            z = modul3_lauf(cfg, a.limit, (a.nur,) if a.nur else ("chunks", "beziehungen"))
        except BlockingIOError:
            print("Modul 3 läuft schon (arbeit/modul3.lock)", file=sys.stderr)
            sys.exit(3)
        sys.exit(1 if "abbruch" in z else 0)
    elif a.befehl == "suche":
        from .modul3 import verbinden
        from .suche import Suche
        con = verbinden(cfg.db_pfad)
        suche = Suche(cfg, con)
        treffer = suche.suchen(a.frage, a.top, a.absender)
        if suche.absender:
            print("Absender: " + ", ".join(suche.absender))
        for t in treffer:
            f = json.loads(t["felder"] or "{}")
            seite = f" S. {t['seite_von']}" if t["seite_von"] else ""
            print(f"{t['wert']:.4f}  {f.get('datum') or '–'}  {f.get('absender') or '–'}  {t['md_pfad']}{seite}")
            print("    " + t["text"][:200].replace("\n", " "))
            if t["dubletten"]:
                print(f"    + {len(t['dubletten'])} gleich abgelegt: " + ", ".join(x["md_pfad"] for x in t["dubletten"]))
    elif a.befehl == "wiki":
        from . import wiki
        if a.modell or a.url:
            cfg.daten.setdefault("wiki", {})
            cfg.daten["wiki"].update({k: v for k, v in (("llm_modell", a.modell), ("llm_url", a.url)) if v})
        con = wiki.verbinden(cfg.db_pfad)
        if a.plan:
            print(wiki.plan_text(wiki.plan(cfg, con)))
        elif a.prompt:
            if not (a.thema and a.jahr):
                sys.exit("--prompt braucht --thema und --jahr")
            ziel = wiki.prompt_ausgeben(cfg, a.thema[0], a.jahr[0])
            print(f"Prompt: {ziel} ({ziel.stat().st_size} Bytes)" if ziel else "keine Dokumente für diese Seite")
        elif a.schreiben:
            print(wiki.schreiben_alle(cfg, con))
        else:
            if a.neu:
                print(f"{wiki.zuruecksetzen(cfg, con, a.thema, a.jahr)} Seiten werden neu erzeugt")
            try:
                z = wiki.lauf(cfg, a.thema, a.jahr, a.limit)
            except BlockingIOError:
                print("Wiki-Lauf läuft schon (arbeit/wiki.lock)", file=sys.stderr)
                sys.exit(3)
            sys.exit(1 if "abbruch" in z else 0)
    elif a.befehl == "entscheidungen-reparieren":
        from . import modul3
        sicherungen = a.sicherung if a.sicherung is not None else sorted(
            cfg.home.glob("sicherung-*/doku.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
        modul3.entscheidungen_reparieren(cfg, modul3.verbinden(cfg.db_pfad), sicherungen)
    elif a.befehl == "anhaenge-fehlen":
        from .lauf import fehlende_anhaenge
        print("datum\tabsender\tbetreff\tanhang\tgroesse\tmail")
        for x in fehlende_anhaenge(cfg, db.verbinden(cfg.db_pfad)):
            print("\t".join(str(x[k] or "") for k in ("datum", "absender", "betreff", "anhang", "groesse", "mail")))
    elif a.befehl == "okf":
        from .okf import pruefen
        probleme = pruefen(cfg.ablage)
        print("\n".join(probleme) or "OKF-Prüfer: keine Probleme")
        sys.exit(1 if probleme else 0)
    elif a.befehl == "web":
        import uvicorn
        from .web import app
        uvicorn.run(app, host=cfg["web"]["host"], port=a.port or cfg["web"]["port"])
