# doku-rag

Lokale Pipeline für Schreiben und E-Mails des täglichen Lebens.

Modul 1: PDFs und `.eml` vom NAS in sortierte Markdown-Dateien im Open Knowledge Format (OKF) umwandeln, mit OCR, Index je Ordner und kleiner Weboberfläche zur Nachbearbeitung. Modul 2: Werte normalisieren (Datum, Frist, Betrag mit Währung, IBAN, Kennungen, Telefon) und Schreibweisen von Personen und Organisationen zusammenführen. Plan: [PLAN.md](PLAN.md).

## Stand

Modul 1 ist gebaut: spiegeln (mehrere Quellordner), erkennen, lesen (inkl. OCR), Felder, Sortieren, Schreiben (OKF-`.md`, `index.md`, `Übersicht.md`, `log.md` mit Themenwechseln), OKF-Prüfer nach jedem Lauf und die Weboberfläche mit „Dokumente“, „Prüfen“ (auch mehrere Dokumente auf einmal einem Thema zuweisen, bessere Fassung eines Mail-Anhangs hochladen), „Themen“, „Ignoriert“. Nächster Schritt laut Plan: Probelauf mit ca. 100 Dokumenten, Regeln in `themen.toml` nachschärfen, dann Vollimport.

Modul 2 ist gebaut (nur Regeln, kein LLM) und läuft am Ende jedes `doku lauf` mit:

- **Werte** je Dokument in `x-doku-werte` (Art, Rohwert, Normalwert, Quelle, Seite, feste ID `<Dokument-ID 12 Zeichen>#<Nr>`) und als Tabelle im Abschnitt `# Werte` der `.md`. Daten → `JJJJ-MM-TT`, Beträge → `1234.50` + `EUR`, IBAN ohne Leerzeichen mit Prüfsumme, Kennungen (Kunden-, Vertrags-, Versicherungs-, Rechnungs-, Steuernummer, Aktenzeichen …) ohne Leerzeichen, Telefon → `+49…`. Fristen: festes Datum („bis zum …“) oder berechnet, wenn sie ab dem Datum des Schreibens laufen; hängt eine Frist an Zugang oder Bekanntgabe, kommt sie nach „Prüfen“. Ebenso nicht eindeutige Daten („03/04/2026“), Beträge („1,500 EUR“) und IBAN mit falscher Prüfsumme.
- **Aliase**: je Person/Organisation eine OKF-Seite `Ablage/akteure/{organisationen,personen}/<name>.md` (`type: Organisation`/`Person`, `x-doku-aliase`, Liste der Dokumente); Dokumente verlinken darauf (`x-doku-akteure`). Sicher zusammengeführt wird bei gleichem Schlüssel (z. B. „FA Musterstadt“ = „Finanzamt Musterstadt“), gleicher Mail-Domain oder fast gleicher Schreibweise einer Organisation; Ähnliches (Teil-Schreibweise, Mail-Domain im Namen, gleiche IBAN, gleicher Nachname) wird Vorschlag im Reiter „Aliase“ (zusammenführen / getrennt lassen / abtrennen).
- In „Prüfen“ zeigt die Spalte „Modul“, woher ein Fall kommt (Filter `?modul=2`); unklare Werte korrigierst du auf der Seite des Dokuments. Deine Entscheidungen stehen in `doku.sqlite` (`werte_korrekturen`, `alias_entscheidungen`) und gelten bei jedem Neulauf.

## Einrichten

Voraussetzungen (Ubuntu): `smbclient`, `tesseract-ocr` mit `deu`, [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
```

NAS-Zugang als Datei `~/.config/doku/smb-auth` (chmod 600, **nie ins Repo**):

```
username = ...
password = ...
```

Beim ersten Aufruf entsteht `~/doku/` mit `config.toml` und `themen.toml` (Vorlagen in `vorlagen/`). Dort `eigene_namen` eintragen, damit Empfänger in Briefen erkannt werden. Anderer Ort: Umgebungsvariable `DOKU_HOME`.

## Benutzen

```bash
uv run doku lauf                                   # alle Stufen, Quellordner aus config.toml
uv run doku lauf --ordner inbox_1 --limit 10       # Probelauf an 10 Dateien eines anderen Ordners
uv run doku lauf --muster '*.eml'                  # nur Mails
uv run doku werte                                  # nur Modul 2 (Werte und Aliase)
uv run doku okf                                    # Ablage mit dem OKF-Prüfer prüfen
uv run doku web                                    # Weboberfläche auf http://127.0.0.1:8080
uv run pytest                                      # Tests mit künstlichen Dateien
```

Quellordner stehen in `config.toml` unter `[nas] ordner`, ein Name oder eine Liste (z. B. `["Inbox", "inbox_1"]`). Ein leerer Ordner wird übersprungen, ohne etwas als verschwunden zu markieren. Löst der Name des NAS nicht auf, bei `server` den vollen Namen eintragen (z. B. `ls220d692.fritz.box`).

Weboberfläche dauerhaft (startet nach Neustart wieder): `vorlagen/doku-web.service` nach `~/.config/systemd/user/` kopieren, dann `systemctl --user enable --now doku-web.service`. Nur im Tailnet erreichbar machen: `tailscale serve --bg --https=8443 http://127.0.0.1:8080` (abschalten mit `tailscale serve --https=8443 off`).

Stündlich per systemd (Benutzer-Timer): `vorlagen/doku-lauf.{service,timer}` nach `~/.config/systemd/user/` kopieren, dann `systemctl --user enable --now doku-lauf.timer`.

## Aufbau

| Datei | Stufe |
|---|---|
| `src/doku/nas.py` | 1 Spiegeln per `smbclient` (nur `ls`/`get`, kein Mount, kein sudo) nach `Ablage/originale/` |
| `src/doku/lauf.py` | Ablauf, 2 Erkennen (SHA-256, Magic Bytes, Dubletten), Idempotenz, Retry |
| `src/doku/pdf.py` | 3 PDF-Text je Seite (PyMuPDF), OCR mit Tesseract nur für Seiten mit zu wenig/kaputtem Text |
| `src/doku/mail.py` | 3 Mails: Kopf, Text/HTML, PDF-Anhänge (mit OCR), weitergeleitete Mails, Werbung |
| `src/doku/felder.py` | 4/5 Absender, Empfänger, Datum, Betreff per Regeln; Thema per `themen.toml` |
| `src/doku/schreiben.py` | 6 OKF-`.md` (atomar, fremde Schlüssel und `# Notizen` bleiben), Indexdateien, `log.md` |
| `src/doku/okf.py` | OKF-Prüfer (Frontmatter, `type`, reservierte Namen, Links), läuft nach jedem Lauf |
| `src/doku/werte.py` | Modul 2: Werte aus dem Text normalisieren |
| `src/doku/aliase.py` | Modul 2: Schreibweisen zu Personen/Organisationen zusammenführen |
| `src/doku/modul2.py` | Modul 2: Ablauf, Tabellen, `.md` ergänzen, Akteur-Seiten |
| `src/doku/web.py` | Weboberfläche (FastAPI + Jinja) |

Idempotenz: Gespiegelt wird nur Neues (Größe/Änderungszeit), gelesen nur ohne passenden Cache (`arbeit/lesung/`), geschrieben nur bei neuer `SCHREIB_VERSION` oder einer Korrektur. Ein kaputtes Dokument hält den Lauf nicht auf; nach 3 Fehlversuchen bleibt es in „Prüfen“. Ist das NAS weg oder der Quellordner leer, bricht der Lauf ab, ohne etwas als verschwunden zu markieren.

Modul 2 rechnet Werte nur neu, wenn sich Lesung, Dokumentdatum, Korrekturen oder `WERTE_VERSION` ändern, und schreibt eine Datei nur, wenn sich ihr Inhalt ändert. Schreibt Modul 1 eine `.md` neu, bleiben `x-doku-werte`/`x-doku-akteure` als fremde Schlüssel erhalten und Modul 2 ergänzt den Abschnitt `# Werte` im selben Lauf wieder.
