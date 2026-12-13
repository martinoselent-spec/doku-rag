"""Kleiner OKF-Prüfer (v0.3) für die Ablage. Läuft nach jedem Lauf mit.

Geprüft wird: Frontmatter lesbar, `type` in jedem Konzept vorhanden, `okf_version` in der
Wurzel-index.md, reservierte Namen nur als Verzeichnis-/Verlaufsdatei, relative Links auflösbar (außer im Verlauf
log.md, dessen alte Einträge auf verschobene Dateien zeigen dürfen).
"""

import re
from pathlib import Path
from urllib.parse import unquote

import yaml

RESERVIERT = {"index.md", "log.md"}
OHNE_TYPE = RESERVIERT | {"Übersicht.md"}  # Übersicht.md hat bewusst kein type
ASSETS = {"originale", "nacharbeit"}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def _frontmatter(text: str):
    """(frontmatter, rest) oder (None, text) ohne Frontmatter. Wirft yaml.YAMLError."""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None, text
    return yaml.safe_load(m[1]) or {}, text[m.end():]


def _ziele(fm: dict, body: str):
    for m in LINK.finditer(body):
        yield m[1]
    if isinstance(fm, dict):
        if isinstance(fm.get("resource"), str):
            yield fm["resource"]
        for q in fm.get("sources") or []:
            if isinstance(q, dict) and isinstance(q.get("resource"), str):
                yield q["resource"]


def _extern(ziel: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", ziel)) or ziel.startswith(("#", "/"))


def pruefen(ablage: Path) -> list[str]:
    """Liste der Probleme als Text (Pfad relativ zur Ablage). Leer = alles in Ordnung."""
    probleme = []
    if not ablage.is_dir():
        return probleme
    wurzel = ablage.resolve()
    for p in sorted(ablage.rglob("*.md")):
        rel = p.relative_to(ablage)
        if rel.parts[0] in ASSETS or any(t.startswith(".") for t in rel.parts):
            continue
        try:
            fm, body = _frontmatter(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue  # zwischen Auflisten und Lesen von einem parallelen Lauf ersetzt/entfernt
        except (yaml.YAMLError, UnicodeDecodeError) as e:
            probleme.append(f"{rel}: Frontmatter nicht lesbar ({type(e).__name__})")
            continue
        if p.name not in OHNE_TYPE and not (isinstance(fm, dict) and fm.get("type")):
            probleme.append(f"{rel}: Konzept ohne type")
        if p.name in RESERVIERT and isinstance(fm, dict) and fm.get("type"):
            probleme.append(f"{rel}: reservierter Name als Konzept")
        if rel == Path("index.md") and not (isinstance(fm, dict) and fm.get("okf_version")):
            probleme.append(f"{rel}: okf_version fehlt")
        if p.name == "log.md":
            continue  # Verlauf: alte Einträge dürfen auf verschobene/gelöschte Dateien zeigen
        for ziel in _ziele(fm or {}, body):
            if _extern(ziel):
                continue
            pfad = (p.parent / unquote(ziel.split("#")[0])).resolve()
            if not pfad.is_relative_to(wurzel):
                probleme.append(f"{rel}: Link zeigt aus der Ablage hinaus")
            elif not pfad.exists():
                probleme.append(f"{rel}: Link nicht auflösbar: {ziel}")
    return probleme
