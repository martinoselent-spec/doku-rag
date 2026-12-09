"""Pfade und Konfiguration. Alles liegt unter DOKU_HOME (Standard ~/doku)."""

import os
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

VORLAGEN = Path(__file__).resolve().parents[2] / "vorlagen"


@dataclass
class Config:
    home: Path
    daten: dict
    themen: dict

    @property
    def ablage(self) -> Path:
        return self.home / "Ablage"

    @property
    def originale(self) -> Path:
        return self.ablage / "originale"

    @property
    def nacharbeit(self) -> Path:
        return self.ablage / "nacharbeit"

    @property
    def arbeit(self) -> Path:
        return self.home / "arbeit"

    @property
    def db_pfad(self) -> Path:
        return self.home / "doku.sqlite"

    @property
    def themen_pfad(self) -> Path:
        return self.home / "themen.toml"

    def __getitem__(self, key):
        return self.daten[key]

    def themen_neu_laden(self):
        self.themen = tomllib.loads(self.themen_pfad.read_text(encoding="utf-8"))


def laden() -> Config:
    home = Path(os.environ.get("DOKU_HOME", "~/doku")).expanduser()
    for d in (home, home / "arbeit", home / "Ablage" / "originale"):
        d.mkdir(parents=True, exist_ok=True)
    for name in ("config.toml", "themen.toml"):
        if not (home / name).exists():
            shutil.copy(VORLAGEN / name, home / name)
    daten = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    themen = tomllib.loads((home / "themen.toml").read_text(encoding="utf-8"))
    return Config(home, daten, themen)
