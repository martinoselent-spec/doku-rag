# doku-rag

Lokale Pipeline für Schreiben und E-Mails des täglichen Lebens.

Modul 1: PDFs und `.eml` vom NAS in sortierte Markdown-Dateien im Open Knowledge Format (OKF) umwandeln, mit OCR, Index je Ordner und kleiner Weboberfläche zur Nachbearbeitung. Modul 2: Werte normalisieren (Datum, Frist, Betrag mit Währung, IBAN, Kennungen, Telefon) und Schreibweisen von Personen und Organisationen zusammenführen. Modul 3a: Chunks, Embeddings, Hybridsuche und Beziehungen mit wörtlichem Beleg. Modul 3b: Themen-Wiki je Thema und Jahr (vorbereitet, wartet auf das starke Modell). Plan: [PLAN.md](PLAN.md).

## Stand

Modul 1 ist gebaut: spiegeln (mehrere Quellordner), erkennen, lesen (inkl. OCR), Felder, Sortieren, Schreiben (OKF-`.md`, `index.md`, `Übersicht.md`, `log.md` mit Themenwechseln), OKF-Prüfer nach jedem Lauf und die Weboberfläche mit „Dokumente“, „Prüfen“ (auch mehrere Dokumente auf einmal einem Thema zuweisen, bessere Fassung eines Mail-Anhangs hochladen), „Themen“, „Ignoriert“. Nächster Schritt laut Plan: Probelauf mit ca. 100 Dokumenten, Regeln in `themen.toml` nachschärfen, dann Vollimport.

Modul 2 ist gebaut (nur Regeln, kein LLM) und läuft am Ende jedes `doku lauf` mit:

- **Werte** je Dokument in `x-doku-werte` (Art, Rohwert, Normalwert, Quelle, Seite, feste ID `<Dokument-ID 12 Zeichen>#<Nr>`) und als Tabelle im Abschnitt `# Werte` der `.md`. Daten → `JJJJ-MM-TT`, Beträge → `1234.50` + `EUR`, IBAN ohne Leerzeichen mit Prüfsumme, Kennungen (Kunden-, Vertrags-, Versicherungs-, Rechnungs-, Steuernummer, Aktenzeichen …) ohne Leerzeichen, Telefon → `+49…`. Fristen: festes Datum („bis zum …“) oder berechnet, wenn sie ab dem Datum des Schreibens laufen; hängt eine Frist an Zugang oder Bekanntgabe, kommt sie nach „Prüfen“. Ebenso nicht eindeutige Daten („03/04/2026“), Beträge („1,500 EUR“) und IBAN mit falscher Prüfsumme.
- **Aliase**: je Person/Organisation eine OKF-Seite `Ablage/akteure/{organisationen,personen}/<name>.md` (`type: Organisation`/`Person`, `x-doku-aliase`, Liste der Dokumente); Dokumente verlinken darauf (`x-doku-akteure`). Sicher zusammengeführt wird bei gleichem Schlüssel (z. B. „FA Musterstadt“ = „Finanzamt Musterstadt“), gleicher Mail-Domain oder fast gleicher Schreibweise einer Organisation; Ähnliches (Teil-Schreibweise, Mail-Domain im Namen, gleiche IBAN, gleicher Nachname) wird Vorschlag im Reiter „Aliase“ (zusammenführen / getrennt lassen / abtrennen).
- In „Prüfen“ zeigt die Spalte „Modul“, woher ein Fall kommt (Filter `?modul=2`); unklare Werte korrigierst du auf der Seite des Dokuments. Deine Entscheidungen stehen in `doku.sqlite` (`werte_korrekturen`, `alias_entscheidungen`) und gelten bei jedem Neulauf.

Modul 3a ist gebaut (exakte Suche, Plan Abschnitt 11) und läuft am Ende jedes `doku lauf` mit oder einzeln mit `doku index`:

- **Chunks** an natürlichen Grenzen (Seite, Absatz, Tabelle, Mailzitat, Anhang), ca. 400–600 Tokens, Logik aus dem alten `chunks.py`. Ein Chunk geht nie über die Grenze eines Anhangs oder zwischen eigenem Mailtext und Zitat.
- **Embeddings** mit `bge-m3` (1024 Dimensionen) über Ollama, Cache je Eingabe-Hash (Modell + Text) in `doku.sqlite` (Tabelle `embeddings`); nichts wird doppelt berechnet. Ein Wechsel des Embedding-Modells heißt alles neu einbetten (passiert von selbst, weil der Hash das Modell enthält).
- **Suche**: Hybrid aus Vektor (Kosinus, numpy im Speicher) und Volltext (SQLite FTS5, BM25), zusammengeführt per Reciprocal Rank Fusion wie im alten `suche.py`. Befehl `doku suche "…"` oder Reiter „Suche“. Statt Qdrant reicht bei einigen tausend Chunks SQLite: eine Datei, keine weitere Software.
- **Absender in der Frage**: Nennt die Frage einen Absender („neuestes Schreiben der HUK“), stehen dessen Dokumente vorn, bei „letzte/neueste/älteste“ nach Datum geordnet. Erkannt wird über die Akteure aus Modul 2 (Name, Schreibweisen), allgemeine Wörter wie „Versicherung“ oder „Bank“ allein reichen nicht. Alternativ Feld „Absender“ im Reiter „Suche“ bzw. `doku suche "…" --absender HUK`. Dokumente anderer Absender folgen danach.
- **Beziehungen**: Ein LLM liest jedes Dokument (die ersten 12 000 Zeichen) und liefert Beziehungen als JSON (`sendet_an`, `fordert_zahlung`, `setzt_frist`, `kuendigt` …) mit wörtlichem Beleg. Das Programm sucht jeden Beleg im Originaltext und bestimmt daraus Quelle und Seite. Nur wörtlich gefundene Beziehungen gelten als belegt und kommen in die `.md` (`x-doku-beziehungen`, Abschnitt `# Beziehungen` mit Links auf die Akteur-Seiten aus Modul 2). Unbelegte und unbrauchbare LLM-Antworten gehen nach „Prüfen“ (Modul 3); dort „stimmt“ oder „verwerfen“, die Entscheidung gilt auch nach einem Neulauf.
- **LLM austauschbar**: OpenAI-kompatibler Endpunkt, Adresse und Modellname in `config.toml` `[modul3]` (`llm_url`, `llm_modell`, `embed_url`, `embed_modell`). Standard ist `qwen3:4b-instruct-2507` (Modelltest 06.12.2026), über Ollama als `doku-qwen3-4b` mit 16k Kontext, weil Ollamas OpenAI-Schnittstelle sonst nur 4096 Tokens nimmt:

```bash
printf 'FROM qwen3:4b-instruct-2507-q4_K_M\nPARAMETER num_ctx 16384\nPARAMETER temperature 0\n' > Modelfile
ollama create doku-qwen3-4b -f Modelfile
```

Idempotent und wiederaufnehmbar: Jedes Dokument wird einzeln gespeichert; neu bearbeitet wird nur, wenn sich Text, Kopf, Modell, Prompt oder Parameter ändern. Nach einem Abbruch (Laptop schläft, Strom weg) macht `doku index` dort weiter, wo es aufgehört hat. Ist der Server dreimal in Folge nicht erreichbar, bricht der Lauf ab. Es läuft immer nur ein Modul-3-Lauf (Sperre `arbeit/modul3.lock`); läuft schon einer, überspringt `doku lauf` Modul 3. Die Ausgabe enthält nur Anzahlen; die Zusammenfassung jedes Laufs steht in `arbeit/modul3.log`.

**Modul 3b, Themen-Wiki** (vorbereitet, Plan Abschnitt 11, 3b): eine Seite je Thema und Jahr unter `Ablage/wiki/`, dazu eine Überblicksseite je Thema. Das LLM liefert Aussagen mit Quellen als JSON und setzt für Beträge, Daten und Nummern nur Platzhalter auf die Werte aus Modul 2 (`{{D3.W2}}`); das Programm füllt sie ein. Selbst geschriebene Werte, unbekannte Platzhalter und unklare Werte kommen nach „Prüfen“ (Reiter „Wiki“). Eigenes Modell in `config.toml` `[wiki]` (z. B. Gaming-PC), eigener Befehl, läuft als Stapel nachts (`vorlagen/doku-wiki.timer`):

```bash
uv run doku wiki --plan                              # Seitenplan (nur Anzahlen)
uv run doku wiki --thema Versicherungen --jahr 2025  # eine Seite
uv run doku wiki                                     # alle Seiten
uv run doku wiki --schreiben                         # Werte neu einfüllen, ohne LLM
uv run python werkzeuge/wiki_vergleich.py --help     # Modellvergleich (Testplan)
```

**Stammdaten (Wissensmanifest)**, Reiter „Einstellungen“: feste Angaben, die als gesetzt gelten (du, Ehefrau, Kinder, Wohnorte, Fahrzeuge mit Kennzeichen, Verträge mit Nummern). Die Datei liegt in `~/doku/stammdaten.toml`, nicht im Repo (persönliche Daten, zusätzlich in `.gitignore`); Aufbau siehe `src/doku/stammdaten.py`, bearbeiten per Formular oder als TOML-Text. Wirkung:

- Modul 2: Personen und Organisationen aus den Stammdaten werden fest zu einem Akteur mit diesem Namen zusammengeführt (auch Mail-Adressen und Namensvarianten aus „Schreibweisen“); zwei Einträge werden nie zusammengelegt. Orte, Fahrzeuge und Verträge werden eigene Akteur-Seiten (`akteure/orte|fahrzeuge|vertraege/`). Kommt eine Kennung als Wert oder wörtlich im Volltext vor, wird das Dokument mit dem Eintrag verknüpft (Rolle „betrifft“); eine fast gleiche Kennung kommt nach „Prüfen“ („weicht von den Stammdaten ab“).
- Modul 3a: Bezugswörter („meine Frau“, „unser Auto“, aus dem Bezug oder den Schreibweisen) und Kennungen ordnen Beziehungen dem Eintrag zu, ohne LLM. Über eine Kennung verknüpfte Einträge stehen mit kurzer Beschreibung als bekannte Beteiligte im Prompt. Widerspricht eine belegte Beziehung „gehört zu“ den Stammdaten, kommt sie nach „Prüfen“. Aus den Stammdaten entstehen keine Beziehungen ohne Beleg.
- Graph: Einträge sind Basis-Knoten (Raute, dicker Rand), „gehört zu“ eine gestrichelte Linie mit dem Bezug.
- Was nach einer Änderung neu läuft: Modul 2 und die Zuordnung der Beziehungen sofort beim Speichern (1–20 s, länger nur, wenn sich Kennungen ändern). Modul 3a wertet nur die Dokumente neu aus, deren Prompt sich geändert hat (die mit einer Kennung verknüpft sind); die Zahl steht nach dem Speichern auf der Seite, ausgeführt wird es beim nächsten `doku lauf` oder mit `doku index --nur beziehungen`.

Langer Lauf unabhängig von der Sitzung und mit wachgehaltenem Laptop (auch bei zugeklapptem Deckel):

```bash
systemd-run --user --unit=doku-index --collect -E PYTHONUNBUFFERED=1 -p WorkingDirectory=$PWD \
  systemd-inhibit --what=sleep:idle:handle-lid-switch --who=doku-rag --why="Modul 3a" --mode=block \
  ~/.local/bin/uv run doku index
journalctl --user -u doku-index -f        # Fortschritt (nur Anzahlen)
systemctl --user stop doku-index          # anhalten; der nächste Aufruf macht weiter
```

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
uv run doku index                                  # nur Modul 3a (Chunks, Embeddings, Beziehungen)
uv run doku index --limit 20                       # Stichprobe: die ersten 20 Dokumente
uv run doku index --nur chunks                     # nur Chunks und Embeddings, ohne LLM
uv run doku suche "Kfz-Versicherung Beitrag 2024"  # Hybridsuche
uv run doku suche "neueste Rechnung" --absender HUK  # Dokumente dieses Absenders zuerst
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
| `src/doku/felder.py` | 4/5 Absender, Empfänger, Datum (markiertes Briefdatum vor Fristen, nie nach der Änderungszeit der Datei, sonst Prüfen), Betreff per Regeln; Thema per `themen.toml` |
| `src/doku/schreiben.py` | 6 OKF-`.md` (atomar, fremde Schlüssel und `# Notizen` bleiben), Indexdateien, `log.md` |
| `src/doku/okf.py` | OKF-Prüfer (Frontmatter, `type`, reservierte Namen, Links), läuft nach jedem Lauf |
| `src/doku/werte.py` | Modul 2: Werte aus dem Text normalisieren |
| `src/doku/aliase.py` | Modul 2: Schreibweisen zu Personen/Organisationen zusammenführen |
| `src/doku/modul2.py` | Modul 2: Ablauf, Tabellen, `.md` ergänzen, Akteur-Seiten |
| `src/doku/chunks.py` | Modul 3a: Chunks an natürlichen Grenzen |
| `src/doku/llm.py` | Modul 3a: OpenAI-kompatibler Endpunkt für LLM und Embeddings |
| `src/doku/suche.py` | Modul 3a: Hybridsuche (Vektor + FTS5, RRF) |
| `src/doku/beziehungen.py` | Modul 3a: Prompt, Beleg wörtlich prüfen, Akteure aus Modul 2 zuordnen |
| `src/doku/modul3.py` | Modul 3a: Ablauf, Tabellen, Wiederaufnahme, `.md` ergänzen |
| `src/doku/web.py` | Weboberfläche (FastAPI + Jinja) |

Idempotenz: Gespiegelt wird nur Neues (Größe/Änderungszeit), gelesen nur ohne passenden Cache (`arbeit/lesung/`), geschrieben nur bei neuer `SCHREIB_VERSION` oder einer Korrektur. Ein kaputtes Dokument hält den Lauf nicht auf; nach 3 Fehlversuchen bleibt es in „Prüfen“. Ist das NAS weg oder der Quellordner leer, bricht der Lauf ab, ohne etwas als verschwunden zu markieren.

Modul 2 rechnet Werte nur neu, wenn sich Lesung, Dokumentdatum, Korrekturen oder `WERTE_VERSION` ändern, und schreibt eine Datei nur, wenn sich ihr Inhalt ändert. Schreibt Modul 1 eine `.md` neu, bleiben `x-doku-werte`/`x-doku-akteure` als fremde Schlüssel erhalten und Modul 2 ergänzt den Abschnitt `# Werte` im selben Lauf wieder.
