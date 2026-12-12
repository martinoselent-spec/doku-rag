"""OKF-.md, index.md, Übersicht.md und log.md schreiben (atomar)."""

import email.utils
import os
import re
from datetime import date
from pathlib import Path
from urllib.parse import quote

import yaml

from . import VERSION
from .db import jetzt

RESERVIERT = {"index", "log", "übersicht"}
EIGENE = ("type title description resource tags status sources generated verified "
          "x-doku-id x-doku-message-id x-doku-datum x-doku-absender x-doku-empfaenger "
          "x-doku-thema x-doku-jahr x-doku-nas-pfad x-doku-dubletten x-doku-anhaenge "
          "x-doku-seiten x-doku-qualitaet x-doku-pruefen x-doku-fehler").split()


def atomar(pfad: Path, text: str):
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name("." + pfad.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, pfad)


def slug(s: str, n: int) -> str:
    s = (s or "").translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae",
                                           "Ö": "Oe", "Ü": "Ue", "ß": "ss"}))
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")
    return s[:n].rstrip("-")


def kurzname(absender: str) -> str:
    """'Service <service@versicherung.de>' -> 'Service', sonst Domain."""
    name, adr = email.utils.parseaddr(absender or "")
    if name:
        return name
    if "@" in adr:
        return adr.split("@")[1].split(".")[-2] if adr.count(".") else adr
    return absender or ""


def dateiname(felder: dict, doc_id: str, ersatz: str = "") -> str:
    teile = [felder.get("datum") or "ohne-Datum", slug(kurzname(felder.get("absender")), 30),
             slug(felder.get("betreff") or ersatz, 60)]
    name = "_".join(t for t in teile if t) or doc_id[:8]
    if name.lower() in RESERVIERT:
        name += "_" + doc_id[:8]
    return name + ".md"


def rel_link(von_ordner: Path, ziel: Path) -> str:
    return quote(os.path.relpath(ziel, von_ordner).replace(os.sep, "/"))


def _de(d):
    try:
        return date.fromisoformat(d).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return "unbekanntem Datum"


def _bestehend(pfad: Path):
    """Frontmatter und '# Notizen' einer vorhandenen .md lesen (bleiben erhalten)."""
    if not pfad.exists():
        return {}, ""
    text = pfad.read_text(encoding="utf-8")
    fm = {}
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if m:
        try:
            fm = yaml.safe_load(m[1]) or {}
        except yaml.YAMLError:
            fm = {}
    n = re.search(r"^# Notizen\s*\n(.*)\Z", text, re.S | re.M)
    return fm, (n[1].strip() if n else "")


def _seiten_md(seiten, fussnote, ebene="##"):
    out = []
    for i, s in enumerate(seiten, 1):
        out.append(f"{ebene} Seite {i}")
        if s["qualitaet"] == "ocr":
            out.append(f"*(per OCR gelesen, Konfidenz {s['konfidenz']} %)*")
        out.append((s["text"] or "*(leer)*") + f"[^{fussnote}]")
        out.append("")
    return out


def dokument(cfg, d: dict, lesung: dict, alter_pfad: Path | None) -> Path:
    """Schreibt die .md eines Dokuments und gibt ihren Pfad (absolut) zurück."""
    f = d["felder"]
    ordner = cfg.ablage / f["jahr"] / f["thema"]
    ziel = ordner / dateiname(f, d["id"], Path(d["nas_pfad"]).stem)
    if ziel.exists() and alter_pfad != ziel:
        alt_fm, _ = _bestehend(ziel)
        if alt_fm.get("x-doku-id") != d["id"]:
            ziel = ziel.with_name(ziel.stem + "_" + d["id"][:8] + ".md")
    original = cfg.originale / d["nas_pfad"]
    link = rel_link(ordner, original)
    ist_mail = d["typ"] == "mail"
    typ = "E-Mail" if ist_mail else "Brief"
    absender_kurz = kurzname(f.get("absender")) or "unbekannt"
    anh = lesung.get("anhaenge", []) if ist_mail else []

    beschr = f"{typ} von {absender_kurz}"
    if f.get("empfaenger"):
        beschr += f" an {kurzname(f['empfaenger'])}"
    beschr += f" vom {_de(f.get('datum'))}"
    if anh:
        beschr += f" mit {len(anh)} Anhang" + ("" if len(anh) == 1 else "en")
    beschr += "."
    f["beschreibung"] = beschr

    pruefen = d["pruefen"]
    fehler = [x for x in (d["fehler"] or "").split(",") if x]
    stabil = not pruefen and not fehler and f["thema"] != "Unsortiert"
    mtime = None
    try:
        mtime = date.fromtimestamp(original.stat().st_mtime).isoformat()
    except OSError:
        pass

    sources = [{"id": "original", "resource": link,
                "title": "Original-Mail (.eml)" if ist_mail else "Original-PDF (Spiegel vom NAS)"}]
    if mtime:
        sources[0]["last_modified"] = mtime
    for a in anh:
        quelle = {"id": f"anhang-{a['nr']}", "resource": link, "title": f"Anhang {a['nr']}: {a['name']}"}
        if a.get("ersatz"):  # nachbearbeitet: zeigt auf die korrigierte Datei, "original" bleibt
            quelle["resource"] = rel_link(ordner, cfg.nacharbeit / d["id"] / a["ersatz"])
            quelle["title"] += " (nachbearbeitet)"
        elif a.get("quelle"):  # in der Mail-Datei leer, vom NAS ergänzt
            quelle["resource"] = rel_link(ordner, cfg.originale / a["quelle"])
            quelle["title"] += " (vom NAS ergänzt)"
        sources.append(quelle)

    fm = {
        "type": typ,
        "title": f.get("betreff") or Path(d["nas_pfad"]).stem,
        "description": beschr,
        "resource": link,
        "tags": [slug(f["thema"], 40).lower(), f["jahr"], "e-mail" if ist_mail else "brief"],
        "status": "stable" if stabil else "draft",
        "sources": sources,
        "generated": {"by": f"doku-rag/{VERSION}", "at": jetzt()},
    }
    if d.get("verified_at"):
        fm["verified"] = {"by": "human:martino", "at": d["verified_at"]}
        fm["status"] = "stable"
    fm["x-doku-id"] = d["id"]
    if ist_mail and lesung["kopf"].get("message_id"):
        fm["x-doku-message-id"] = lesung["kopf"]["message_id"]
    for k in ("datum", "absender", "empfaenger", "thema", "jahr"):
        if f.get(k):
            fm[f"x-doku-{k}"] = f[k]
    fm["x-doku-nas-pfad"] = d["nas_url"]
    if d["dubletten"]:
        fm["x-doku-dubletten"] = d["dubletten"]
    if anh:
        fm["x-doku-anhaenge"] = [{"nr": a["nr"], "name": a["name"], "id": f"{d['id']}#{a['nr']}",
                                  "sha256": a.get("sha256"), "status": a["status"]} for a in anh]
    if not ist_mail:
        fm["x-doku-seiten"] = len(lesung["seiten"])
        fm["x-doku-qualitaet"] = [s["qualitaet"] for s in lesung["seiten"]]
    fm["x-doku-pruefen"] = pruefen
    if fehler:
        fm["x-doku-fehler"] = fehler

    alt_fm, notizen = _bestehend(alter_pfad if alter_pfad and alter_pfad.exists() else ziel)
    for k, v in alt_fm.items():  # fremde Schlüssel erhalten (OKF)
        if k not in EIGENE and k not in fm:
            fm[k] = v

    body = [f"{typ} vom {_de(f.get('datum'))}, Thema [{f['thema']}](index.md), "
            f"[Original]({link}).", ""]
    if ist_mail:
        body += ["# Mail", "", lesung["text"] or "*(kein Text)*", ""]
        for a in anh:
            body += [f"# Anhang {a['nr']}: {a['name']}", ""]
            if a.get("seiten"):
                body += _seiten_md(a["seiten"], f"anhang-{a['nr']}")
            elif a.get("mail"):
                k = a["mail"]["kopf"]
                body += [f"Weitergeleitete Mail von {k.get('von')} vom {_de(k.get('datum'))}, "
                         f"Betreff: {k.get('betreff')}", "", a["mail"]["text"] or "", ""]
            elif a["status"] == "fehlt":
                body += ["*(Anhang fehlt in der Mail-Datei: 0 Byte, beim Export nicht mitgespeichert. "
                         "Bessere Fassung in „Prüfen“ hochladen oder die Mail neu exportieren)*", ""]
            elif a["status"] == "fehler":
                body += ["*(Anhang konnte nicht gelesen werden, siehe Prüfen)*", ""]
            else:
                body += [f"*(nur aufgeführt: {a['typ']})*", ""]
        for a in anh:
            if a.get("ersatz"):
                body.append(f"[^anhang-{a['nr']}]: Anhang {a['nr']}, nachbearbeitete Fassung "
                            f"([PDF]({rel_link(ordner, cfg.nacharbeit / d['id'] / a['ersatz'])})).")
            elif a.get("quelle"):
                body.append(f"[^anhang-{a['nr']}]: Anhang {a['nr']}, in der Mail-Datei leer, ergänzt aus "
                            f"[{Path(a['quelle']).name.replace(']', ')')}]({rel_link(ordner, cfg.originale / a['quelle'])}) vom NAS.")
            else:
                body.append(f"[^anhang-{a['nr']}]: Anhang {a['nr']} der Original-Mail.")
    else:
        body += ["# Inhalt", ""] + _seiten_md(lesung["seiten"], "original")
        body.append("[^original]: Original-PDF.")
    body += ["", "# Notizen", "", notizen, ""]

    text = "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000) \
        + "---\n\n" + "\n".join(body)
    atomar(ziel, text)
    if alter_pfad and alter_pfad != ziel and alter_pfad.exists():
        alter_pfad.unlink()
        _leere_ordner_weg(alter_pfad.parent, cfg.ablage)
    return ziel


def _leere_ordner_weg(ordner: Path, bis: Path):
    while ordner != bis and ordner.is_dir():
        rest = [p for p in ordner.iterdir() if p.name not in ("index.md", "Übersicht.md")]
        if rest:
            break
        for p in ordner.iterdir():
            p.unlink()
        ordner.rmdir()
        ordner = ordner.parent


def _zelle(s):
    return (s or "").replace("|", "\\|").replace("\n", " ")


def indizes(cfg, docs: list[dict]):
    """Alle index.md und Übersicht.md neu erzeugen (bei ~1000 Dokumenten in Sekunden)."""
    baum = {}
    for d in docs:
        f = d["felder"]
        baum.setdefault(f["jahr"], {}).setdefault(f["thema"], []).append(d)

    for jahr, themen in baum.items():
        for thema, liste in themen.items():
            ordner = cfg.ablage / jahr / thema
            liste.sort(key=lambda d: d["felder"].get("datum") or "")
            idx = [f"# {thema} {jahr}", ""]
            tab = [f"# {thema} {jahr}", "",
                   "| Datum | Absender | Empfänger | Betreff | Typ | Datei | Original |",
                   "|---|---|---|---|---|---|---|"]
            for d in liste:
                f, md = d["felder"], Path(d["md_pfad"]).name
                warn = lambda k: " ⚠" if k in d["pruefen"] else ""
                titel = f.get("betreff") or Path(d["nas_pfad"]).stem
                idx.append(f"* [{_zelle(titel)}]({quote(md)}) - {d['felder'].get('beschreibung', '')}")
                orig = rel_link(ordner, cfg.originale / d["nas_pfad"])
                endung = "eml" if d["typ"] == "mail" else "PDF"
                tab.append(f"| {f.get('datum') or ''}{warn('datum')} | {_zelle(f.get('absender'))}{warn('absender')}"
                           f" | {_zelle(f.get('empfaenger'))}{warn('empfaenger')}"
                           f" | {_zelle(titel)}{warn('betreff')} | {'E-Mail' if d['typ'] == 'mail' else 'Brief'}"
                           f" | [md]({quote(md)}) | [{endung}]({orig}) |")
            atomar(ordner / "index.md", "\n".join(idx) + "\n")
            atomar(ordner / "Übersicht.md", "\n".join(tab) + "\n")
        jidx = [f"# {jahr}", ""] + [f"* [{t}]({quote(t)}/index.md) - {len(l)} Dokumente"
                                     for t, l in sorted(themen.items())]
        jtab = [f"# {jahr}", "", "| Thema | Anzahl |", "|---|---|"] + \
               [f"| [{t}]({quote(t)}/Übersicht.md) | {len(l)} |" for t, l in sorted(themen.items())]
        atomar(cfg.ablage / jahr / "index.md", "\n".join(jidx) + "\n")
        atomar(cfg.ablage / jahr / "Übersicht.md", "\n".join(jtab) + "\n")

    wurzel = cfg.ablage / "index.md"
    fm, _ = _bestehend(wurzel)
    fm = {"okf_version": "0.3", "title": "Ablage",
          "description": "Schreiben und E-Mails des täglichen Lebens, sortiert nach Jahr und Thema.",
          **{k: v for k, v in fm.items() if k not in ("okf_version", "title", "description")}}
    zaehl = {j: sum(len(l) for l in t.values()) for j, t in baum.items()}
    jahre = sorted(baum, reverse=True)
    extra = "\n\n* [Akteure](akteure/index.md) - Personen und Organisationen (Modul 2)" \
        if (cfg.ablage / "akteure" / "index.md").exists() else ""
    if (cfg.ablage / "wiki" / "index.md").exists():
        extra += "\n* [Themen-Wiki](wiki/index.md) - eine Seite je Thema und Jahr (Modul 3b)"
    atomar(wurzel, "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n\n# Ablage\n\n"
           + "\n".join(f"* [{j}]({j}/index.md) - {zaehl[j]} Dokumente" for j in jahre) + extra + "\n")
    atomar(cfg.ablage / "Übersicht.md", "# Übersicht\n\n| Jahr | Anzahl |\n|---|---|\n"
           + "\n".join(f"| [{j}]({j}/Übersicht.md) | {zaehl[j]} |" for j in jahre) + "\n")


def log(cfg, eintraege: list[str]):
    pfad = cfg.ablage / "log.md"
    heute = date.today().isoformat()
    alt = pfad.read_text(encoding="utf-8") if pfad.exists() else "# Verlauf\n"
    kopf, _, rest = alt.partition("\n")
    neu = "\n".join(f"* {e}" for e in eintraege)
    if rest.lstrip().startswith(f"## {heute}"):
        rest = rest.lstrip().replace(f"## {heute}\n", f"## {heute}\n{neu}\n", 1)
        atomar(pfad, f"{kopf}\n\n{rest}")
    else:
        atomar(pfad, f"{kopf}\n\n## {heute}\n{neu}\n{rest}")
