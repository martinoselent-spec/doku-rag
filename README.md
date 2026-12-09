# doku-rag

Lokale Pipeline für Schreiben und E-Mails des täglichen Lebens.

Modul 1: PDFs und `.eml` vom NAS in sortierte Markdown-Dateien im Open Knowledge Format (OKF) umwandeln, mit OCR, Index je Ordner und kleiner Weboberfläche zur Nachbearbeitung. Plan: [PLAN.md](PLAN.md).

## Stand

Modul 1 ist gebaut: spiegeln (mehrere Quellordner), erkennen, lesen (inkl. OCR), Felder, Sortieren, Schreiben (OKF-`.md`, `index.md`, `Übersicht.md`, `log.md` mit Themenwechseln), OKF-Prüfer nach jedem Lauf und die Weboberfläche mit „Dokumente“, „Prüfen“ (auch mehrere Dokumente auf einmal einem Thema zuweisen, bessere Fassung eines Mail-Anhangs hochladen), „Themen“, „Ignoriert“. Nächster Schritt laut Plan: Probelauf mit ca. 100 Dokumenten, Regeln in `themen.toml` nachschärfen, dann Vollimport.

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
uv run doku okf                                    # Ablage mit dem OKF-Prüfer prüfen
uv run doku web                                    # Weboberfläche auf http://127.0.0.1:8080
uv run pytest                                      # Tests mit künstlichen Dateien
```

Quellordner stehen in `config.toml` unter `[nas] ordner`, ein Name oder eine Liste (z. B. `["Inbox", "inbox_1"]`). Ein leerer Ordner wird übersprungen, ohne etwas als verschwunden zu markieren. Löst der Name des NAS nicht auf, bei `server` den vollen Namen eintragen (z. B. `ls220d692.fritz.box`).

Weboberfläche dauerhaft (startet nach Neustart wieder): `vorlagen/doku-web.service` nach `~/.config/systemd/user/` kopieren, dann `systemctl --user enable --now doku-web.service`. Nur im Tailnet erreichbar machen, auch direkt per Tailscale-IP (`http://<tailscale-ip>:8080`): `tailscale serve --bg --tcp=8080 tcp://127.0.0.1:8080` (abschalten mit `tailscale serve --tcp=8080 off`). Eine HTTP-Weiterleitung (`--http`/`--https`) reagiert nur auf den Hostnamen, nicht auf die IP.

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
| `src/doku/web.py` | Weboberfläche (FastAPI + Jinja) |

Idempotenz: Gespiegelt wird nur Neues (Größe/Änderungszeit), gelesen nur ohne passenden Cache (`arbeit/lesung/`), geschrieben nur bei neuer `SCHREIB_VERSION` oder einer Korrektur. Ein kaputtes Dokument hält den Lauf nicht auf; nach 3 Fehlversuchen bleibt es in „Prüfen“. Ist das NAS weg oder der Quellordner leer, bricht der Lauf ab, ohne etwas als verschwunden zu markieren.
