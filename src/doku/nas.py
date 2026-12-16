"""Spiegeln vom NAS per smbclient (nur lesend, kein Mount, kein sudo).

Auf das NAS wird nie geschrieben: es werden nur `ls` und `get` benutzt.
"""

import os
import re
import subprocess
from datetime import datetime
from pathlib import Path, PurePosixPath

SYSTEMDATEIEN = {"thumbs.db", ".ds_store", "desktop.ini", "mediaid.bin"}
SYSTEMORDNER = {"@eadir", "#recycle", "trashbox", ".streams"}

# "  Name mit Leerzeichen.pdf      A   108202  Wed Oct  7 11:01:14 2026"
ZEILE = re.compile(r"^  (.+?)\s+([ADHNRS]*)\s+(\d+)\s+(\w{3} \w{3} [ \d]\d \d\d:\d\d:\d\d \d{4})$")


class NasFehler(Exception):
    """Vorübergehender Fehler (NAS weg). Zählt nicht als Versuch."""


def _smb(cfg, befehl: str, timeout=300, ueber_eingabe=False) -> str:
    """ueber_eingabe: Befehl über stdin statt -c schicken. Bei -c trennt smbclient an jedem „;“,
    auch in Anführungszeichen; Dateinamen mit Semikolon gehen nur so."""
    nas = cfg["nas"]
    auth = os.path.expanduser(nas["auth"])
    if not os.path.exists(auth):
        raise NasFehler(f"Zugangsdatei fehlt: {auth}")
    try:
        p = subprocess.run(
            ["smbclient", f"//{nas['server']}/{nas['freigabe']}", "-A", auth]
            + ([] if ueber_eingabe else ["-c", befehl]),
            input=befehl + "\n" if ueber_eingabe else None, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise NasFehler("smbclient Zeitüberschreitung") from e
    if p.returncode != 0 or "NT_STATUS_" in p.stdout + p.stderr:
        meldung = (p.stdout + p.stderr).strip().splitlines()[-1:] or ["?"]
        raise NasFehler(f"smbclient: {meldung[0]}")
    return p.stdout


def quellordner(cfg) -> list[str]:
    """`ordner` in config.toml darf ein Name oder eine Liste sein."""
    o = cfg["nas"]["ordner"]
    return [o] if isinstance(o, str) else list(o)


def _q(s: str) -> str:
    return '"' + s.replace('"', '') + '"'


def auflisten(cfg, ordner):
    """Liste (relativer Pfad, Größe, mtime) aller Dateien im Quellordner, rekursiv."""
    out = _smb(cfg, f"cd {_q(ordner)}; recurse ON; ls")
    basis = "\\" + ordner.strip("/\\").replace("/", "\\")
    akt = ""
    dateien = []
    for zeile in out.splitlines():
        if zeile.startswith("\\"):
            # Kopfzeile eines Unterordners, z. B. "\inbox_1\Steuer"
            rel = zeile[len(basis):] if zeile.lower().startswith(basis.lower()) else zeile
            akt = rel.strip("\\").replace("\\", "/")
            continue
        m = ZEILE.match(zeile)
        if not m:
            continue
        name, attr, groesse, datum = m.groups()
        if "D" in attr or name in (".", ".."):
            continue
        pfad = PurePosixPath(akt) / name if akt else PurePosixPath(name)
        teile = [t.lower() for t in pfad.parts]
        if teile[-1] in SYSTEMDATEIEN or teile[-1].startswith("._") or "H" in attr \
                or any(t in SYSTEMORDNER for t in teile[:-1]):
            continue
        mtime = datetime.strptime(" ".join(datum.split()), "%a %b %d %H:%M:%S %Y").isoformat()
        dateien.append((str(pfad), int(groesse), mtime))
    return dateien


def holen(cfg, rel: str, ziel: Path, ordner):
    """Eine Datei vom NAS nach `ziel` kopieren (atomar über .part)."""
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(ziel.name + ".part")
    quelle = (ordner.strip("/") + "/" + rel).replace("/", "\\")
    _smb(cfg, f"get {_q(quelle)} {_q(str(tmp))}", ueber_eingabe=True)
    os.replace(tmp, ziel)


def smb_url(cfg, nas_pfad: str) -> str:
    """nas_pfad = "<Quellordner>/<relativer Pfad>" wie in der Tabelle `dateien`."""
    nas = cfg["nas"]
    return f"smb://{nas['server']}/{nas['freigabe']}/{nas_pfad}"
