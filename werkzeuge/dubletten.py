"""Doppelte Dokumente finden, die die Byte-Prüfung (SHA-256 der Datei) nicht erkennt. Nur lesend.

    uv run python werkzeuge/dubletten.py            # Anzahlen je Art
    uv run python werkzeuge/dubletten.py --beispiele 5   # zusätzlich Beispiele (Datum, Betreff gekürzt, ID-Anfang)

Arten:
  inhalt      gleicher Text (normalisiert), andere Datei-Bytes (z. B. neu gespeichert, neu exportiert)
  anhang      eine einzelne PDF hat denselben Text wie ein Anhang einer Mail, die schon in der Ablage ist
  message_id  gleiche Message-ID, aber nicht zusammengeführt (Betreff oder Datum weichen ab)
  geloescht   in Prüfen gelöscht, aber mit anderen Bytes wiedergekommen
  felder      gleicher Absender, gleiches Datum, gleicher Betreff, Text aber verschieden (nur Hinweis)
"""

import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from doku import config, db  # noqa: E402

AKTIV = ("fertig", "pruefen", "ignoriert")


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[\W_]+", "", text)


def pdf_text(seiten) -> str:
    return norm("".join(s.get("text") or "" for s in seiten or []))


def main():
    beispiele = int(sys.argv[sys.argv.index("--beispiele") + 1]) if "--beispiele" in sys.argv else 0
    cfg = config.laden()
    con = db.verbinden(cfg.db_pfad)
    docs = {}
    for r in con.execute("SELECT id FROM dokumente WHERE status IN ('fertig','pruefen','ignoriert','geloescht','ersetzt')"):
        d = db.dok(con, r["id"])
        cache = cfg.arbeit / "lesung" / f"{d['id']}.json"
        d["lesung"] = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        docs[d["id"]] = d

    def zeile(d):
        f = d["felder"]
        return f"{d['id'][:10]} {d['typ'] or '?':4} {d['status']:9} {f.get('datum') or '-':10} {(f.get('betreff') or '')[:60]}"

    gruppen = defaultdict(list)
    # inhalt
    nach_text = defaultdict(list)
    for d in docs.values():
        l = d["lesung"]
        if l.get("typ") == "pdf":
            t = pdf_text(l.get("seiten"))
        elif l.get("typ") == "mail":
            k = l.get("kopf") or {}
            t = norm((k.get("betreff") or "") + (l.get("text") or "")) + "|" + \
                "|".join(pdf_text(a.get("seiten")) for a in l.get("anhaenge", []))
        else:
            continue
        if len(t) >= 50:
            nach_text[(l["typ"], t)].append(d)
    for g in nach_text.values():
        if len([d for d in g if d["status"] in AKTIV]) > 1:
            gruppen["inhalt"].append(g)
        elif any(d["status"] == "geloescht" for d in g) and any(d["status"] in AKTIV for d in g):
            gruppen["geloescht"].append(g)

    # anhang: einzelne PDF == Anhang einer aktiven Mail
    anhang_text = defaultdict(list)
    for d in docs.values():
        if d["status"] in AKTIV and d["lesung"].get("typ") == "mail":
            for a in d["lesung"].get("anhaenge", []):
                t = pdf_text(a.get("seiten"))
                if len(t) >= 50:
                    anhang_text[t].append(d)
    for d in docs.values():
        if d["status"] in AKTIV and d["lesung"].get("typ") == "pdf":
            t = pdf_text(d["lesung"].get("seiten"))
            if t in anhang_text:
                gruppen["anhang"].append([d] + anhang_text[t])

    # message_id ohne Zusammenführung
    nach_mid = defaultdict(list)
    for d in docs.values():
        k = d["lesung"].get("kopf") or {}
        if d["status"] in AKTIV and d["lesung"].get("typ") == "mail" and k.get("message_id"):
            nach_mid[k["message_id"]].append(d)
    gruppen["message_id"] = [g for g in nach_mid.values() if len(g) > 1]

    # felder
    schon = {d["id"] for art in ("inhalt", "anhang", "message_id") for g in gruppen[art] for d in g}
    nach_feld = defaultdict(list)
    for d in docs.values():
        f = d["felder"]
        if d["status"] in AKTIV and f.get("datum") and f.get("betreff") and f.get("absender"):
            nach_feld[(norm(f["absender"]), f["datum"], norm(f["betreff"]))].append(d)
    gruppen["felder"] = [g for g in nach_feld.values() if len(g) > 1 and not {d["id"] for d in g} <= schon]

    print(f"Dokumente gesamt (mit Lesung): {sum(1 for d in docs.values() if d['lesung'])}")
    print(f"Byte-gleiche Dubletten (schon erkannt, NAS-Pfade): {sum(len(d['dubletten']) for d in docs.values())}")
    for art in ("inhalt", "geloescht", "anhang", "message_id", "felder"):
        g = gruppen[art]
        in_pruefen = sum(1 for x in g if any(d["status"] == "pruefen" for d in x))
        print(f"{art:10} Gruppen: {len(g):4}  davon mit Dokument in Prüfen: {in_pruefen}")
        for x in g[:beispiele]:
            print("   ---")
            for d in x:
                print("   " + zeile(d))


if __name__ == "__main__":
    main()
