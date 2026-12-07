"""Befehle: doku lauf | doku web"""

import argparse
import sys

from . import config, nas


def main():
    ap = argparse.ArgumentParser(prog="doku")
    sub = ap.add_subparsers(dest="befehl", required=True)
    l = sub.add_parser("lauf", help="alle Stufen einmal durchlaufen")
    l.add_argument("--ordner", help="anderer Quellordner auf der Freigabe (Standard aus config.toml)")
    l.add_argument("--muster", help="nur Dateien, deren Pfad auf dieses Muster passt, z. B. '*.eml'")
    l.add_argument("--limit", type=int, help="höchstens so viele Dateien spiegeln (Probelauf)")
    l.add_argument("--ohne-nas", action="store_true", help="nicht spiegeln, nur Vorhandenes verarbeiten")
    w = sub.add_parser("web", help="Weboberfläche starten")
    w.add_argument("--port", type=int)
    a = ap.parse_args()
    cfg = config.laden()

    if a.befehl == "lauf":
        from .lauf import lauf
        try:
            lauf(cfg, a.ordner, a.muster, a.limit, a.ohne_nas)
        except nas.NasFehler as e:
            print(f"NAS nicht erreichbar, Lauf abgebrochen: {e}", file=sys.stderr)
            sys.exit(2)
    elif a.befehl == "web":
        import uvicorn
        from .web import app
        uvicorn.run(app, host=cfg["web"]["host"], port=a.port or cfg["web"]["port"])
