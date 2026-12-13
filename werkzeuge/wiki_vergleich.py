"""Modellvergleich für das Themen-Wiki (Modul 3b), Testplan in PLAN.md Abschnitt 11, 3b.

Erzeugt die ausgewählten Wiki-Seiten mit jedem Modell ganz neu und legt je Modell eine Kopie der Seiten und eine
Bewertungsliste unter arbeit/wikitest/<modell>/ ab. Auf dem Bildschirm erscheinen nur Anzahlen.

    uv run python werkzeuge/wiki_vergleich.py --url http://100.116.246.122:11434/v1 \
        --modell qwen3:30b-a3b-instruct-2507 --modell qwen3.6:35b-a3b \
        --seite Versicherungen:2024 --seite Behörden:2024

Danach je Modell `bewertung.csv` ausfüllen (Spalte „urteil“: richtig | falsch | unvollständig) und am Ende
`--auswerten` aufrufen: Tabelle mit Anteil richtiger Aussagen, Funden und Sekunden je Modell.
"""

import argparse
import csv
import json
import re
import shutil
import sys
import time

from doku import config, wiki


def _name(modell: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "_", modell)


def lauf(cfg, url, modelle, seiten):
    themen = sorted({t for t, _ in seiten})
    jahre = sorted({j for _, j in seiten})
    for modell in modelle:
        cfg.daten.setdefault("wiki", {}).update({"llm_modell": modell, **({"llm_url": url} if url else {})})
        con = wiki.verbinden(cfg.db_pfad)
        for t, j in seiten:
            con.execute("DELETE FROM wiki_stand WHERE seite=?", (wiki.seite_schluessel(t, j),))
        con.commit()
        t0 = time.time()
        z = wiki.lauf(cfg, themen, jahre, log=lambda *_: None)
        ziel = cfg.arbeit / "wikitest" / _name(modell)
        ziel.mkdir(parents=True, exist_ok=True)
        zeilen, kennzahlen = [], {"modell": modell, "sekunden": round(time.time() - t0), "fehler": z["fehler"],
                                  "aussagen": 0, "verworfen_ohne_quelle": 0, "pruefen": {}}
        for t, j in seiten:
            key = wiki.seite_schluessel(t, j)
            st = con.execute("SELECT roh, verworfen, status FROM wiki_stand WHERE seite=?", (key,)).fetchone()
            p = wiki.seite_pfad(cfg, t, j)
            if p.exists():
                shutil.copy(p, ziel / p.name)
            if not st or not st["roh"]:
                continue
            kennzahlen["verworfen_ohne_quelle"] += st["verworfen"] or 0
            for abschnitt, liste in json.loads(st["roh"]).items():
                for x in liste:
                    kennzahlen["aussagen"] += 1
                    zeilen.append({"seite": key, "abschnitt": abschnitt,
                                   "schluessel": wiki.aussage_schluessel(key, abschnitt, x["text"]),
                                   "quellen": len(x["quellen"]), "text": x["text"], "urteil": "", "bemerkung": ""})
            for r in con.execute("SELECT grund FROM wiki_pruefen WHERE seite=?", (key,)):
                g = r["grund"].split(":")[0]
                kennzahlen["pruefen"][g] = kennzahlen["pruefen"].get(g, 0) + 1
        with open(ziel / "bewertung.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, ["seite", "abschnitt", "schluessel", "quellen", "text", "urteil", "bemerkung"])
            w.writeheader()
            w.writerows(zeilen)
        (ziel / "kennzahlen.json").write_text(json.dumps(kennzahlen, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(kennzahlen, ensure_ascii=False))


def auswerten(cfg):
    print("| Modell | Aussagen | richtig | falsch | unvollständig | ohne Quelle verworfen | Prüfen | Sekunden |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for ordner in sorted((cfg.arbeit / "wikitest").iterdir()):
        k = json.loads((ordner / "kennzahlen.json").read_text(encoding="utf-8"))
        with open(ordner / "bewertung.csv", encoding="utf-8") as f:
            urteile = [r["urteil"].strip().lower() for r in csv.DictReader(f)]
        n = {u: urteile.count(u) for u in ("richtig", "falsch", "unvollständig")}
        print(f"| {k['modell']} | {k['aussagen']} | {n['richtig']} | {n['falsch']} | {n['unvollständig']} "
              f"| {k['verworfen_ohne_quelle']} | {sum(k['pruefen'].values())} | {k['sekunden']} |")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--modell", action="append", default=[])
    ap.add_argument("--seite", action="append", default=[], help="Thema:Jahr, mehrfach")
    ap.add_argument("--auswerten", action="store_true")
    a = ap.parse_args()
    cfg = config.laden()
    if a.auswerten:
        return auswerten(cfg)
    if not a.modell or not a.seite:
        sys.exit("--modell und --seite angeben")
    lauf(cfg, a.url, a.modell, [tuple(s.rsplit(":", 1)) for s in a.seite])


if __name__ == "__main__":
    main()
