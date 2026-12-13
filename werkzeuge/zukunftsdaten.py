"""Dokumente mit Datum in der Zukunft untersuchen. Gibt nur Anzahlen aus, keine Inhalte.

    uv run python werkzeuge/zukunftsdaten.py vorher    # merkt sich die betroffenen IDs in arbeit/zukunft.json
    uv run python werkzeuge/zukunftsdaten.py nachher   # Stand derselben Dokumente nach dem Neulauf
"""

import json
import sys
from collections import Counter
from datetime import date

from doku import config, db, felder, lauf


def ursache(cfg, con, d) -> str:
    if d["typ"] == "mail":
        return "Mail-Kopf (Date)"
    if db.korrekturen(con, d["id"]).get("datum"):
        return "von Hand korrigiert"
    cache = cfg.arbeit / "lesung" / f"{d['id']}.json"
    if not cache.exists():
        return "keine Lesung"
    lesung = json.loads(cache.read_text(encoding="utf-8"))
    text = lesung["seiten"][0]["text"] if lesung.get("seiten") else ""
    kopf = "\n".join(felder._zeilen(text, 40))
    ziel = d["felder"].get("datum")
    for dd, a, _ in felder.datums_treffer(kopf):
        if dd.isoformat() == ziel:
            vor = kopf[kopf.rfind("\n", 0, a) + 1:a]
            if felder.FRIST_WORT.search(vor):
                return "Frist/Beginn im Kopf (bis/ab/gültig …)"
            return "Datum im Kopf ohne Fristwort (Lesefehler oder Vorausdatum)"
    return "nicht im Kopf (Seite oder Dateiname)"


def main():
    cfg = config.laden()
    con = db.verbinden(cfg.db_pfad)
    datei = cfg.arbeit / "zukunft.json"
    heute = date.today().isoformat()
    if sys.argv[1:] == ["vorher"]:
        ids, gruende = [], Counter()
        for r in con.execute("SELECT id FROM dokumente WHERE status NOT IN ('geloescht','ersetzt')"):
            d = db.dok(con, r["id"])
            if (d["felder"].get("datum") or "") > heute:
                ids.append(d["id"])
                gruende[ursache(cfg, con, d)] += 1
                st = lauf._stand(cfg, con, d)
                gruende["(dabei Datum nach Änderungszeit der Datei)"] += bool(st and d["felder"]["datum"] > st.isoformat())
        datei.write_text(json.dumps(ids), encoding="utf-8")
        print(f"Datum in der Zukunft: {len(ids)}")
        for g, n in gruende.most_common():
            print(f"  {n}  {g}")
    else:
        ids = json.loads(datei.read_text(encoding="utf-8"))
        z = Counter()
        for i in ids:
            d = db.dok(con, i)
            z["noch Zukunft" if (d["felder"].get("datum") or "") > heute else
              "Datum jetzt plausibel" if d["felder"].get("datum") else "ohne Datum"] += 1
            z["davon Datum in Prüfen"] += "datum" in d["pruefen"]
        alle = sum(1 for r in con.execute("SELECT felder FROM dokumente WHERE status NOT IN ('geloescht','ersetzt')")
                   if (json.loads(r[0] or "{}").get("datum") or "") > heute)
        n_pruefen = sum(1 for r in con.execute("SELECT pruefen FROM dokumente WHERE status NOT IN ('geloescht','ersetzt')")
                        if "datum" in json.loads(r[0] or "[]"))
        print(f"Vorher betroffen: {len(ids)}; " + ", ".join(f"{k}: {v}" for k, v in z.items()))
        print(f"Alle Dokumente mit Zukunftsdatum jetzt: {alle}; Datum in Prüfen insgesamt: {n_pruefen}")


if __name__ == "__main__":
    main()
