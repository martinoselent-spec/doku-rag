# doku-rag – Plan Modul 1: Dokumente in Markdown umwandeln

Stand 11.12.2026, Fassung 3.7 (Themen-Wiki 3b vorbereitet, wartet auf das starke Modell). Module 1, 2 und 3a sind gebaut.

**Neu in 3.7:** Das Themen-Wiki (Modul 3b) ist bis auf das Modell fertig vorbereitet: Themenliste, Seitenaufbau, Regeldatei, Programm mit Platzhaltern und Prüfen, Seitenplan aus den echten Daten (40 Jahresseiten, 113 LLM-Aufrufe) und Testplan für den Gaming-PC (Abschnitt 11, 3b). Ein Trockenlauf mit dem kleinen 4B-Modell hat den Ablauf bestätigt und gezeigt, dass es die Platzhalterregel nicht zuverlässig einhält.

**Neu gegenüber Fassung 2:** Wir fangen klein an. Modul 1 macht nur eines: Schreiben und E-Mails vom NAS in saubere, sortierte Markdown-Dateien umwandeln. Keine Suche, keine Embeddings, kein LLM. Der bisherige Hybrid-/RAG-Plan wird zu späteren Modulen (Abschnitt 11).

**Neu in 3.6:** **Kensaku** ([yjid/kensaku](https://github.com/yjid/kensaku), MIT) kommt als **optionale, parallele Schnellsuche** über den Ordner `Ablage/` auf dem Laptop dazu (Abschnitt 11, „Später“, und Entscheidung Nr. 15). Es durchsucht die fertigen `.md`-Dateien, ersetzt aber weder Modul 1 noch Modul 3. Module 1 bis 3 bleiben unverändert.

**Neu in 3.5:** Modul 3 bekommt zusätzlich zur exakten Suche ein **Themen-Wiki** nach dem Muster „LLM Wiki“ von Andrej Karpathy: Ein LLM pflegt je Thema und Jahr eine Wiki-Seite (z. B. „Versicherungen 2024“), die auf die Originaldokumente verweist. Das ersetzt das bisher für später geplante Themengedächtnis. Module 1 und 2 bleiben unverändert. Betroffen sind die Abschnitte 9, 11 und 12. Außerdem neu: Google Drive (Tagesbuddy) als Option für eine zweite Quelle.

**Neu in 3.1:** Die `.md`-Dateien folgen von Anfang an dem **Open Knowledge Format (OKF) v0.3** (ursprünglich Google, Spezifikation: [SPEC.md](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md)). Die `Ablage/` ist ein OKF-Bundle und zugleich ein Obsidian-Vault. Betroffen sind die Abschnitte 2, 4, 5, 6, 8 und 10.

## 1. Ziel von Modul 1

- **Eingang:** ein Verzeichnis auf dem NAS mit durchsuchbaren PDFs, Scans und `.eml`-Dateien (mit und ohne PDF-Anhang).
- **Ausgang:** auf dem Laptop ein Ordner mit `.md`-Dateien, sortiert nach **Jahr / Thema**, mit einer **Index-Datei pro Ordner**.
- **Originale bleiben unverändert.** Das NAS wird nur gelesen und auf den Laptop gespiegelt.
- **OCR ist eingebaut** für Scans ohne Text, defekte und schlechte PDFs.
- **Was nicht sauber verarbeitet ist, landet in „Prüfen“** in einer kleinen Weboberfläche im Stil von LightRAG. Dort ergänzt du Felder, stößt OCR an oder löschst eine Datei. Anhänge bleiben dabei sicher beim richtigen Schreiben.
- **Ergebnis:** OKF-`.md`-Dateien und Index-Dateien auf dem Laptop.
- **So einfach wie möglich:** ein Python-Programm, eine Konfigurationsdatei, eine SQLite-Datei, keine Datenbank-Server, kein Docker.

## 2. Überblick

```
NAS-Verzeichnis (nur lesen)
   │  1 spiegeln     rsync, nur neue/geänderte Dateien
   ▼
Laptop (Node 2) ~/doku/
   ├─ arbeit/         Zwischenstände (OCR-Kopien, temporäre Dateien)
   ├─ doku.sqlite     Zustand: Dokumente, Stufen, Fehler, deine Korrekturen
   ├─ themen.toml     Themen und Stichwörter
   ├─ config.toml     Pfade, OCR-Einstellungen, Schwellen
   └─ Ablage/         ERGEBNIS = OKF-Bundle = Obsidian-Vault
        ├─ originale/    1:1-Spiegel des NAS-Verzeichnisses (wird nie verändert)
        ├─ nacharbeit/   ersetzte Mail-Anhänge, je Mail ein Unterordner
        └─ Jahr/Thema/   *.md (OKF-Konzepte) + index.md + Übersicht.md
            ▲
   Stufen (Batch, jederzeit wiederholbar):
     2 erkennen     Dateityp per Magic Bytes, SHA-256 = Dokument-ID
     3 lesen        PDF-Text je Seite, OCR wo nötig; Mail zerlegen, Anhänge lesen
     4 felder       Absender, Empfänger, Datum, Betreff bestimmen
     5 sortieren    Jahr + Thema per Regeln, sonst „Unsortiert“
     6 schreiben    .md erzeugen (atomar), index.md + Übersicht.md der betroffenen Ordner, log.md
   Weboberfläche (localhost / Tailscale), Stil LightRAG: Dokumente, Prüfen, Themen
```

Ein Aufruf `doku lauf` macht alle Stufen nacheinander. Ein systemd-Timer startet ihn stündlich (bei ca. 10 Dokumenten pro Tag reicht das). Die Ablage bleibt nur auf dem Laptop; auf das NAS wird nichts geschrieben.

## 3. Bausteine und Werkzeuge

Jeder Baustein ist ein eigenes kleines Modul mit fester Schnittstelle, damit sich ein Werkzeug austauschen lässt, ohne den Rest anzufassen.

| Baustein | Werkzeug (Vorschlag) | Austauschbar gegen | Herkunft |
|---|---|---|---|
| Spiegeln | `rsync -a` vom per SMB gemounteten NAS (`//ls220d692/local`, nur lesen, Quellordner `share/inbox`) | eigener Kopierer in Python | neu, Ausschlussliste aus altem Projekt |
| Typ erkennen | Magic Bytes (`%PDF`, Mail-Kopfzeilen) | `python-magic` | `erkennung.py` alt |
| Dokument-ID | SHA-256 des Inhalts | – | `ingest.py` alt |
| PDF-Text | PyMuPDF (Text je Seite), `pymupdf4llm` für Markdown mit Überschriften/Tabellen | Docling, Marker | neu |
| OCR | Tesseract `deu+eng`, nur für Seiten mit zu wenig Text; Vorverarbeitung (Otsu, DPI aus eingebettetem Bild) | `ocrmypdf` | `pdf.py` alt |
| Mails | Python `email` (Standardbibliothek): Kopf, Text-/HTML-Teil, Anhänge | – | `mail.py` alt |
| HTML-Mails → Text | `html2text` oder `markdownify` | – | neu |
| Felder | Regeln: Mail-Kopf; bei Briefen Datums-Regex, „Betreff“/„Betr.“, Briefkopf | später LLM (Colibri) | neu |
| Sortieren | Stichwortregeln aus `themen.toml` | später LLM | neu |
| Zustand | SQLite (eine Datei) | – | alt, verschlankt |
| Weboberfläche | FastAPI + HTML-Vorlagen (Jinja) + htmx, Aufbau wie LightRAG | Flask | neu |

Paketverwaltung mit `uv` wie im alten Projekt.

## 4. Datenfluss im Detail

**1 Spiegeln.** `rsync` kopiert neue und geänderte Dateien nach `Ablage/originale/`. Der Spiegel liegt bewusst im Bundle: Nach OKF darf ein Link nur auf Dateien innerhalb des Bundles zeigen, sonst gilt er als extern. So öffnen Obsidian und andere OKF-Leser das Original-PDF direkt. Gelöschte Dateien auf dem NAS werden im Spiegel **nicht** gelöscht, sondern in der Datenbank als „auf NAS verschwunden“ markiert. Ist das NAS nicht erreichbar oder das Verzeichnis leer, bricht der Lauf ab, ohne etwas als verschwunden zu markieren (Schutz aus `ueberwachung.py`).

**2 Erkennen.** Für jede Datei: SHA-256 berechnen, Typ per Magic Bytes. Gleicher Hash an zwei Orten = ein Dokument (Dublette wird im Index vermerkt, nicht doppelt abgelegt). Systemdateien (`Thumbs.db`, `.DS_Store`, `@eaDir` …) werden übersprungen. Andere Typen (Word, Bilder) bekommen den Code `unsupported` und erscheinen in „Prüfen“. Hashes, die du in „Prüfen“ gelöscht hast, werden übersprungen.

**3 Lesen.**
- *PDF:* Text je Seite. Hat eine Seite weniger als ca. 50 Zeichen echten Text oder besteht überwiegend aus Bild, wird nur diese Seite per OCR gelesen. Schlechter Text (viele Zeichensalat-Zeichen) gilt auch als „zu wenig Text“. OCR läuft auf einer Kopie in `arbeit/`, nie auf dem Original. Abgeschnittene PDFs (`%%EOF` fehlt) und verschlüsselte PDFs werden erkannt.
- *Mail:* Kopf (Von, An, Cc, Datum, Betreff, Message-ID), Text bevorzugt als `text/plain`, sonst HTML zu Markdown. Jeder PDF-Anhang wird wie ein PDF gelesen (inkl. OCR). Andere Anhänge werden nur aufgeführt. Weitergeleitete Mails (`.eml` im Anhang) eine Ebene tief.
- *Werbung/Newsletter* werden ignoriert: Kopfzeilen `List-Unsubscribe` oder `Precedence: bulk`, dazu eine Absenderliste in `config.toml`. Sie bekommen keine `.md`, stehen aber in der Weboberfläche unter „Ignoriert“ und lassen sich mit einem Klick doch ablegen.
- *Anlagen von Briefen* stecken in derselben PDF und landen als weitere Seiten in der `.md` des Briefs (Abschnitt 8).
- Jede Seite bekommt eine **Qualitätsangabe**: `text`, `ocr` (mit mittlerer Tesseract-Konfidenz) oder `leer`.

**4 Felder.** Mail: direkt aus dem Kopf. Brief/PDF: Datum per Regex (deutsche Formate, das späteste plausible Datum im Briefkopf), Betreff aus Zeilen mit „Betreff“, „Betr.“ oder der fett gesetzten Zeile vor „Sehr geehrte…“, Absender aus dem Briefkopf (erste Zeilen bzw. Rücksendezeile über der Anschrift), Empfänger aus dem Anschriftenfeld. Was unsicher ist, bleibt leer und wird als „prüfen“ markiert. Deine Korrekturen aus der Weboberfläche haben immer Vorrang.

**5 Sortieren.**
- *Jahr* = Jahr des Dokumentdatums; fehlt das, Mail-Datum; fehlt das, Änderungsdatum der Datei (dann „prüfen“).
- *Thema* = erste passende Regel aus `themen.toml`, z. B.:
  ```toml
  [Versicherungen]
  stichwoerter = ["Versicherungsschein", "Police", "Beitragsrechnung", "Schadennummer"]
  absender     = ["Allianz", "HUK", "DEVK"]

  [Behörden]
  stichwoerter = ["Bescheid", "Aktenzeichen", "Rechtsbehelfsbelehrung"]
  absender     = ["Finanzamt", "Stadt ", "Landratsamt"]

  [Finanzen]
  stichwoerter = ["Kontoauszug", "IBAN", "Depot", "Kreditvertrag"]
  ```
  Treffer im Absender zählen mehr als im Text. Kein klarer Sieger → `Unsortiert`.
- **Startliste (entschieden):** Versicherungen, Behörden, Finanzen, Wohnung, Auto, Gesundheit, Arbeit, Verträge, dazu `Unsortiert`.
- **Neue Themen**: einfach einen Abschnitt in `themen.toml` ergänzen oder in der Weboberfläche anlegen. Beim nächsten Lauf werden nur die Dokumente in `Unsortiert` neu geprüft; deine manuellen Zuordnungen bleiben.

**6 Schreiben.** `.md` atomar schreiben (tmp + fsync + rename). Danach `index.md` und `Übersicht.md` nur der Ordner neu erzeugen, die sich geändert haben, und einen Eintrag in `Ablage/log.md` schreiben. Wechselt ein Dokument das Thema, wird die `.md` verschoben und beide Ordner werden aktualisiert. Gibt es die `.md` schon, bleiben fremde Frontmatter-Schlüssel und der Abschnitt `# Notizen` erhalten (OKF verlangt, unbekannte Schlüssel nicht zu löschen).

**Idempotenz:** Jede Stufe merkt sich in `doku.sqlite` den Eingabe-Hash und ihre Version. Ein zweiter Lauf ohne Änderungen tut nichts. Ändert sich ein Werkzeug (z. B. bessere OCR-Einstellung), wird nur die betroffene Stufe neu gerechnet. Ein kaputtes Dokument hält den Lauf nie auf.

## 5. Format der Markdown-Datei (OKF v0.3)

**Was OKF verlangt und was wir daraus machen**
- Jede Dokument-`.md` ist ein OKF-**Konzept**: YAML-Frontmatter, Pflicht ist nur `type`. Unsere Typen: `Brief` und `E-Mail` (OKF erlaubt eigene Typnamen).
- OKF-Standardfelder nutzen wir, wo sie passen: `title` = Betreff, `description` = ein Satz (aus Regeln erzeugt, kein LLM), `resource` = Link zum Original, `tags`, `sources` (Herkunft: Original und Anhänge), `generated`, `verified`, `status`.
- Was OKF nicht kennt (Absender, Empfänger, Datum, Dokument-ID, Anhang-IDs usw.), steht in eigenen Feldern mit dem von OKF empfohlenen Präfix **`x-doku-`**.
- Links sind normale Markdown-Links mit **relativen** Pfaden (keine `[[Wikilinks]]`, die zählen in OKF nicht als Links). In Obsidian die Einstellung „[[Wikilinks]] verwenden“ ausschalten. Leerzeichen in Pfaden werden als `%20` geschrieben; unsere Dateinamen haben ohnehin keine.
- Zeitstempel nach RFC 3339, z. B. `"2026-12-05T10:12:00+01:00"`, Daten als `"2026-03-14"` in Anführungszeichen.
- `status: draft`, solange etwas zu prüfen ist oder das Dokument in „Unsortiert“ liegt; sonst `stable`. Bestätigst du ein Dokument in der Weboberfläche, kommt `verified: {by: "human:martino", at: …}` dazu. Nach OKF gilt das nur, bis die Pipeline den Inhalt neu erzeugt; dann zeigt die Weboberfläche es wieder als „ungeprüft“.

**Zuordnung der Felder**

| Inhalt | Feld | OKF oder eigen |
|---|---|---|
| Art | `type: Brief` / `type: E-Mail` | OKF (Pflicht) |
| Betreff | `title` | OKF |
| Kurzbeschreibung | `description` | OKF |
| Link zum Original | `resource` | OKF |
| Thema, Jahr, Art | `tags` | OKF |
| Herkunft (Original, Anhänge, Korrekturen) | `sources` mit `id`, `resource`, `title`, `last_modified` | OKF |
| Erzeugt von / wann | `generated` | OKF |
| Von dir bestätigt | `verified` | OKF |
| Prüfstatus | `status` | OKF |
| Datum des Schreibens | `x-doku-datum` | eigen |
| Absender | `x-doku-absender` | eigen |
| Empfänger | `x-doku-empfaenger` | eigen |
| Dokument-ID (SHA-256) | `x-doku-id` | eigen |
| Thema / Jahr (für Sortierung) | `x-doku-thema`, `x-doku-jahr` | eigen |
| Pfad auf dem NAS | `x-doku-nas-pfad` | eigen |
| Message-ID der Mail | `x-doku-message-id` | eigen |
| Anhänge mit fester ID und Status | `x-doku-anhaenge` | eigen |
| Seiten, Qualität je Seite | `x-doku-seiten`, `x-doku-qualitaet` | eigen |
| Zu prüfende Felder, Fehlercode | `x-doku-pruefen`, `x-doku-fehler` | eigen |

Dateiname: `JJJJ-MM-TT_Absender_Betreff.md` (gekürzt, ohne Leer- und Sonderzeichen), bei Gleichstand mit Kurz-ID ergänzt. `index.md` und `log.md` sind in OKF reserviert und werden nie als Dokumentname vergeben.

**Brief (PDF)**, Datei `Ablage/2026/Behörden/2026-03-14_Finanzamt_Einkommensteuerbescheid-2025.md`:
```markdown
---
type: Brief
title: Einkommensteuerbescheid 2025
description: Schreiben des Finanzamts Musterstadt an Martino S. vom 14.03.2026 zur Einkommensteuer 2025.
resource: ../../originale/Steuer/2026-03-14_Bescheid.pdf
tags: [behörden, "2026", brief]
status: stable                 # draft, solange x-doku-pruefen nicht leer ist
sources:
  - id: original
    resource: ../../originale/Steuer/2026-03-14_Bescheid.pdf
    title: Original-PDF (Spiegel vom NAS)
    last_modified: "2026-03-14T09:00:00+01:00"
generated: { by: doku-rag/0.1, at: "2026-12-05T10:12:00+01:00" }
x-doku-id: 3f9a1c…             # SHA-256 des Originals
x-doku-datum: "2026-03-14"
x-doku-absender: Finanzamt Musterstadt
x-doku-empfaenger: Martino S.
x-doku-thema: Behörden
x-doku-jahr: "2026"
x-doku-nas-pfad: smb://ls220d692/local/share/inbox/Steuer/2026-03-14_Bescheid.pdf
x-doku-seiten: 3
x-doku-qualitaet: [text, ocr, text]
x-doku-pruefen: []             # z. B. [absender, datum]
---

Brief vom 14.03.2026, Thema [Behörden](index.md), [Original-PDF](../../originale/Steuer/2026-03-14_Bescheid.pdf).

# Inhalt

## Seite 1
…Text…

## Seite 2
…Text (per OCR gelesen, Konfidenz 87 %)…[^original]

[^original]: Original-PDF, Seite 2.

# Notizen
(von Hand, in Obsidian; bleibt bei jedem Neulauf erhalten)
```

**Mail mit Anhang** (eine Datei, Anhangtext eingebettet). Jeder Anhang ist zusätzlich ein `sources`-Eintrag mit eigener `id`, und die Anhang-ID `Mail-ID#Nummer` steht in `x-doku-anhaenge`:
```markdown
---
type: E-Mail
title: Ihre Beitragsrechnung 2026
description: E-Mail von Service (Versicherung) an Martino vom 02.05.2026 mit 1 Anhang (Beitragsrechnung).
resource: ../../originale/Mails/beitrag.eml
tags: [versicherungen, "2026", e-mail]
status: stable
sources:
  - id: original
    resource: ../../originale/Mails/beitrag.eml
    title: Original-Mail (.eml)
    last_modified: "2026-05-02T08:14:00+02:00"
  - id: anhang-1
    resource: ../../originale/Mails/beitrag.eml
    title: "Anhang 1: Beitragsrechnung_2026.pdf"
generated: { by: doku-rag/0.1, at: "2026-12-05T10:12:00+01:00" }
x-doku-id: 7b20e4…             # SHA-256 der .eml
x-doku-message-id: "<abc123@versicherung.de>"
x-doku-datum: "2026-05-02"
x-doku-absender: Service <service@versicherung.de>
x-doku-empfaenger: martino@…
x-doku-thema: Versicherungen
x-doku-jahr: "2026"
x-doku-anhaenge:
  - nr: 1
    name: Beitragsrechnung_2026.pdf
    id: "7b20e4…#1"             # Mail-ID + Nummer = feste Zuordnung
    sha256: 91cc0a…
    status: ok                 # ok | fehler | nachbearbeitet
x-doku-pruefen: []
---

E-Mail vom 02.05.2026, Thema [Versicherungen](index.md), [Original-Mail](../../originale/Mails/beitrag.eml).

# Mail
…Text der Mail…

# Anhang 1: Beitragsrechnung_2026.pdf
## Seite 1
…Text…[^anhang-1]

[^anhang-1]: Anhang 1 der Original-Mail.

# Notizen
```

Wird ein Anhang nachbearbeitet, zeigt sein `sources`-Eintrag auf die korrigierte Datei (`../../nacharbeit/7b20e4…/anhang-1.pdf`) und `status` wird `nachbearbeitet`; der Eintrag `original` bleibt.

## 6. Ordner und Index-Dateien

```
Ablage/                       = OKF-Bundle-Wurzel
  index.md                    OKF: okf_version "0.3", title, description; Liste der Jahre
  log.md                      OKF: Verlauf der Läufe, neuestes Datum oben
  Übersicht.md                Tabelle: Jahre mit Anzahl
  originale/                  Spiegel vom NAS (Assets, keine Konzepte)
  nacharbeit/                 deine Korrekturen (Assets)
  2026/
    index.md                  Themen dieses Jahres
    Übersicht.md              Themen mit Anzahl
    Behörden/
      index.md                OKF-Liste der Dokumente
      Übersicht.md            Tabelle mit allen Spalten (siehe unten)
      2026-03-14_Finanzamt_Einkommensteuerbescheid-2025.md
    Versicherungen/
    Finanzen/
    Unsortiert/
  2025/
    …
```

**Zwei Dateien je Ordner, beide automatisch erzeugt:**
- **`Übersicht.md`** ist die geplante Index-Tabelle (bisher `INDEX.md`, Inhalt unverändert). Sie hat kein `type` im Frontmatter und wird deshalb von OKF-Lesern übersprungen, ist aber in Obsidian die Ansicht für dich.
- **`index.md`** ist die von OKF reservierte Verzeichnisdatei. OKF schreibt dafür eine Liste vor (`* [Titel](datei.md) - Beschreibung`), keine Tabelle. Sie dient anderen Werkzeugen und späteren Modulen.

Warum nicht einfach `INDEX.md`: Auf Windows, macOS und SMB-Freigaben sind `INDEX.md` und `index.md` derselbe Dateiname. Die Tabelle würde mit der OKF-Datei kollidieren, sobald die Ablage einmal auf das NAS oder einen anderen Rechner kopiert wird.

`Übersicht.md` im Themenordner, nach Datum sortiert:

| Datum | Absender | Empfänger | Betreff | Typ | Datei | Original |
|---|---|---|---|---|---|---|
| 2026-03-14 | Finanzamt Musterstadt | Martino S. | Einkommensteuerbescheid 2025 | Brief | [md](2026-03-14_Finanzamt_Einkommensteuerbescheid-2025.md) | [PDF](../../originale/Steuer/2026-03-14_Bescheid.pdf) |
| 2026-05-02 | Service (Versicherung) | martino@… | Ihre Beitragsrechnung 2026 (+1 Anhang) | E-Mail | [md](…) | [eml](…) |

Pflichtspalten Absender, Empfänger, Datum, Betreff, Link zum Original sind enthalten; Typ und Link zur `.md` kommen dazu. Felder mit „prüfen“ bekommen ein ⚠. Optional zusätzlich `index.csv` für Excel. Die Indexdateien werden immer vollständig neu erzeugt, also nicht von Hand bearbeiten (das Frontmatter der Wurzel-`index.md` bleibt erhalten, wie OKF es verlangt).

`index.md` im Themenordner (OKF-Form):
```markdown
# Behörden 2026

* [Einkommensteuerbescheid 2025](2026-03-14_Finanzamt_Einkommensteuerbescheid-2025.md) - Schreiben des Finanzamts Musterstadt an Martino S. vom 14.03.2026 zur Einkommensteuer 2025.
```

`log.md` an der Wurzel (OKF-Form), ein Abschnitt je Tag:
```markdown
# Verlauf

## 2026-12-05
* **Lauf**: 42 neu, 3 Fehler, 5 Unsortiert.
* **Thema geändert**: [Beitragsrechnung 2026](2026/Versicherungen/2026-05-02_Service_Ihre-Beitragsrechnung-2026.md) von Unsortiert nach Versicherungen.
```

**Link zum Original:** relativer Pfad in `originale/`; der NAS-Pfad steht zusätzlich in `x-doku-nas-pfad`.

## 7. Fehlerfälle

Feste Fehlercodes (aus dem alten Projekt übernommen und ergänzt):

| Code | Bedeutung | Was passiert |
|---|---|---|
| `unsupported` | kein PDF und keine Mail | „Prüfen“, keine `.md` |
| `empty` | Datei 0 Byte | „Prüfen“ |
| `corrupt` | PDF/Mail nicht lesbar | „Prüfen“ |
| `truncated` | PDF abgeschnitten (`%%EOF` fehlt) | gelesener Teil wird abgelegt (`draft`), „Prüfen“ |
| `encrypted` | PDF mit Passwort | „Prüfen“ |
| `no_text` | auch nach OCR kein brauchbarer Text | „Prüfen“ |
| `ocr_low` | OCR-Konfidenz unter Schwelle (z. B. 60 %) | abgelegt (`draft`), „Prüfen“ |
| `attachment_failed` | ein Anhang einer Mail scheitert | Mail wird abgelegt, Anhang mit Platzhalter und Status `fehler`, „Prüfen“ |
| `fields_missing` | Datum/Absender/Betreff nicht erkannt | abgelegt (`draft`, ggf. Unsortiert), „Prüfen“ |
| `too_large` | über Größengrenze | „Prüfen“ |
| `disk_full` | Platte voll | ganzer Lauf bricht ab |

Retry: Vorübergehende Fehler (NAS weg, Datei gesperrt) zählen nicht als Versuch. Fehler am Dokument zählen; nach 3 Versuchen bleibt es in „Prüfen“, bis du es bearbeitest.

## 8. Prüfen: die Human-in-the-loop-Stelle

Grundsatz: **Alles, was nicht sauber verarbeitet wurde, landet in „Prüfen“.** Das gilt für Modul 1 und genauso für alle späteren Module. „Prüfen“ ist immer die Stelle, an der du entscheidest; kein Modul übernimmt eine unsichere Entscheidung still.

**Was in Modul 1 nach „Prüfen“ kommt**
- fehlende oder unsichere Angaben für die Index-Datei (Absender, Empfänger, Datum, Betreff) und Dokumente in `Unsortiert`,
- Dokumente ohne Inhalt (`no_text`, `empty`, `corrupt`, `encrypted`, `unsupported`, `too_large`),
- OCR-Probleme (`ocr_low`, `truncated`, `attachment_failed`).

Ein Dokument mit Problemen wird trotzdem abgelegt, soweit möglich (`status: draft`), damit nichts verloren geht. Dokumente ganz ohne Inhalt bekommen keine `.md`, stehen aber in „Prüfen“.

**Was du in „Prüfen“ tun kannst**
1. **Felder ergänzen** (Absender, Empfänger, Datum, Betreff) und **Thema zuweisen**. Die Werte stehen danach in der `.md` und in der Index-Datei.
2. **OCR anstoßen**, wahlweise mit anderen Einstellungen (höhere DPI, Seite drehen, nur Deutsch).
3. **Datei löschen**, wenn sie unbrauchbar ist. Die `.md` und die gespiegelte Kopie verschwinden aus der Ablage, und der Hash wird als „gelöscht“ gesperrt, damit dieselbe Datei nicht wieder eingelesen wird. Du legst danach eine bessere Fassung (neu gescannt, entsperrt) in die Inbox auf dem NAS; sie hat einen neuen Hash und wird beim nächsten Lauf normal verarbeitet. Das Original auf dem NAS fasst das Programm nicht an (nur Leserechte), das alte entfernst du dort selbst.
4. **Geprüft**: setzt `status: stable` und trägt `verified: {by: "human:martino", at: …}` ein (OKF-Vertrauensstufe „vom Menschen geprüft“). Das Dokument verschwindet aus „Prüfen“.
5. **Doch ablegen** für irrtümlich als Werbung erkannte Mails.

**Anlagen von Briefen:** Anlagen sind in der Regel Teil derselben PDF wie der Brief. Eine PDF ergibt deshalb genau eine `.md`; die Anlagenseiten stehen als weitere Seiten darin und gehören damit sicher zum Brief.

**Anhänge von Mails:** Ein Anhang hat immer die feste ID `Mail-ID#Nummer`. Scheitert er, versuchst du zuerst „OCR anstoßen“. Hilft das nicht, kannst du ausnahmsweise **auf der Seite dieser Mail beim betreffenden Anhang** eine bessere Fassung hochladen (`Ablage/nacharbeit/<mail-id>/anhang-1.pdf`). So bleibt die Zuordnung zur Mail sicher; ein Ersatz über die Inbox würde den Anhang von der Mail trennen.

Alle Entscheidungen stehen in `doku.sqlite` (Tabelle `korrekturen`), hängen an der Dokument-ID (Hash) und gelten auch nach jedem Neulauf. Die `.md` wird daraus neu erzeugt. In Obsidian darfst du frei in den Abschnitt `# Notizen` schreiben und eigene Frontmatter-Schlüssel ergänzen; beides bleibt erhalten.

## 9. Weboberfläche im Stil von LightRAG

Aufbau wie die bewährte LightRAG-Oberfläche: eine Leiste mit Reitern oben, darunter eine Dokumenttabelle mit farbigen Status-Kennzeichen, Filter und Detailansicht. Läuft auf dem Laptop (`http://localhost:8080`, über Tailscale auch vom PC erreichbar, ohne Anmeldung nur im Tailnet). Umsetzung schlank mit FastAPI, HTML-Vorlagen und etwas htmx, ohne großes JavaScript-Framework.

| Reiter | Inhalt | ab Modul |
|---|---|---|
| **Dokumente** | alle Dokumente als Tabelle (Datum, Absender, Betreff, Thema, Status: fertig / prüfen / gelöscht / ignoriert), Suche und Filter, Knopf „Lauf starten“, letzter Lauf mit Zahlen | 1 |
| **Prüfen** | alle offenen Fälle mit Grund (fehlende Felder, kein Inhalt, OCR, Unsortiert); je Fall links das Original (PDF im Browser), rechts die erzeugte `.md` mit Eingabefeldern und den Aktionen aus Abschnitt 8; mehrere Dokumente auf einmal einem Thema zuweisen | 1 |
| **Themen** | Themen und Stichwörter (bearbeitet `themen.toml`), neues Thema anlegen | 1 |
| **Ignoriert** | erkannte Werbung/Newsletter, „doch ablegen“ | 1 |
| **Aliase** | Personen und Organisationen mit ihren Schreibweisen, zusammenführen / trennen | 2 |
| **Wissensgraph** | Beziehungen als Graph, wie in LightRAG | 3 |
| **Wiki** | Themen-Wiki-Seiten lesen, Änderungen seit dem letzten Lauf, Aussage als falsch melden (→ „Prüfen“) | 3 |
| **Abfrage** | Fragen an die Dokumente mit Quellen | 4 |

„Prüfen“ zeigt Fälle aus allen Modulen in einer Liste, mit einer Spalte „Modul“ und einem Filter.

## 10. Reihenfolge der Umsetzung (Modul 1)

1. **Gerüst:** Repository `doku-rag`, `uv`-Projekt, `config.toml`, SQLite-Schema, Befehl `doku lauf`.
2. **Spiegeln + Erkennen** mit SMB-Mount (nur lesen), Ausschlussliste, Schutz bei NAS-Ausfall.
3. **PDF lesen** mit Textebene, danach OCR-Logik aus dem alten `pdf.py` übernehmen. Test mit 20 echten PDFs (gute, Scans, schlechte).
4. **Mails** inkl. Anhängen, HTML-Mails und Werbe-Erkennung. Test mit 20 echten `.eml`.
5. **Felder + Sortieren** mit Startliste `themen.toml`; messen, wie viel in `Unsortiert` landet.
6. **Schreiben**: OKF-`.md`, `index.md`, `Übersicht.md`, `log.md`, Ordnerstruktur. Dazu ein kleiner OKF-Prüfer (Frontmatter lesbar, `type` vorhanden, reservierte Namen frei, Links auflösbar), der nach jedem Lauf mitläuft. Test: Ablage in Obsidian öffnen.
7. **Weboberfläche**: zuerst Reiter „Prüfen“ mit allen Aktionen, dann „Dokumente“, „Themen“, „Ignoriert“.
8. **Probelauf** mit ca. 100 Dokumenten, Regeln nachschärfen, dann Vollimport.

Jeder Schritt ist für sich nutzbar und testbar. Übernommener Code aus `/home/ms/Dokumentenwissen` wird vorher gesichert (`git bundle` auf eine andere Platte, die alte Platte sdb ist defekt).

**Ergebnis von Modul 1:** OKF-`.md`-Dateien und Index-Dateien in `~/doku/Ablage`, alles Unsaubere in „Prüfen“.

## 11. Weitere Module

Jedes Modul liest nur die Ergebnisse des vorherigen (`Ablage/` und `doku.sqlite`), schreibt seine eigenen dazu und legt alles Unsichere in „Prüfen“.

### Modul 2 – Normalisierung und Aliase

**Normalisierung:** Werte aus dem Text in eine feste Form bringen.

| Art | Beispiel roh | normalisiert |
|---|---|---|
| Datum | „14. März 2026“, „14.03.26“ | `2026-03-14` |
| Betrag/Währung | „1.234,50 €“, „EUR 1234,5“ | `1234.50` + `EUR` |
| Fristen | „innerhalb eines Monats nach Bekanntgabe“ | Datum, wenn berechenbar, sonst „prüfen“ |
| IBAN, Kunden-, Vertrags-, Versicherungs-, Aktenzeichen | mit Leerzeichen, Varianten | ohne Leerzeichen, geprüft (IBAN-Prüfsumme) |
| Namen, Adressen, Telefon | „Dr. Hans Müller“, „Müller, H.“ | einheitliche Schreibweise |

Werkzeuge: Regeln und kleine Bibliotheken (`dateparser`, `babel`, Regex, IBAN-Prüfung); ein LLM nur für schwierige Fälle. Ergebnis je Dokument: Feld `x-doku-werte` (Art, Rohwert, Normalwert, Seite) und ein Abschnitt `# Werte` in der `.md`. Nicht eindeutige Werte (z. B. „03/04/2026“) → „Prüfen“.

**Aliase:** Unterschiedliche Schreibweisen derselben Person oder Organisation zusammenführen („Finanzamt Musterstadt“, „FA Musterstadt“, „finanzamt-musterstadt.de“). Jede Person/Organisation wird ein eigenes OKF-Konzept (`type: Organisation` bzw. `type: Person`, z. B. `akteure/organisationen/finanzamt-musterstadt.md`) mit `x-doku-aliase`; Dokumente verlinken darauf. Erkennung über Regeln und Ähnlichkeit (`rapidfuzz`, gleiche Adresse, IBAN, Mail-Domain). Unsichere Zusammenführungen → „Prüfen“ (Reiter „Aliase“: zusammenführen oder trennen).

**Ergebnis von Modul 2:** normalisierte Werte und Aliase.

### Stammdaten (Wissensmanifest)

Eine von dir gepflegte Datei mit grundsätzlichen Beziehungen, die als gesetzte Wahrheit gilt: du, Ehefrau, Kinder, Wohnorte (auch frühere), Fahrzeuge mit Kennzeichen, Verträge mit Versicherungs- oder Kundennummer. Format: TOML in `~/doku/stammdaten.toml` (wie `config.toml` und `themen.toml`, nicht im Git), je Eintrag `[[eintrag]]` mit `art` (Person, Organisation, Ort, Fahrzeug, Vertrag), `name`, `bezug`, `gehoert_zu`, `organisation`, `schreibweisen`, `kennungen`, `von`, `bis`, `notiz`. Bearbeiten im Reiter „Einstellungen“.

- **Modul 2:** Einträge gehen allen Regeln und Alias-Entscheidungen vor (feste Gruppe, fester Name, nie zwei Einträge zusammen). Kennungen verknüpfen Dokumente mit dem Eintrag; fast gleiche Kennungen → „Prüfen“.
- **Modul 3a:** Bezugswörter und Kennungen bestimmen den Akteur einer Beziehung; verknüpfte Einträge stehen als Kontext im Prompt. Das LLM leitet aus den Stammdaten nichts ab, jede Beziehung braucht weiter einen wörtlichen Beleg. Widersprüche zu „gehört zu“ → „Prüfen“.
- **Graph:** Einträge sind Basis-Knoten, „gehört zu“ feste Linien.
- **Neulauf nach Änderung:** Modul 2 und die Zuordnung sofort, Modul 3a nur für Dokumente mit geändertem Prompt (Anzahl wird angezeigt).

### Modul 3 – Verarbeitung: Chunks, Embeddings, Beziehungen, Themen-Wiki

Modul 3 hat zwei Teile, die nebeneinander stehen: **3a exakte Suche** (Chunks, Embeddings, Beziehungen mit Belegen) und **3b Themen-Wiki**. 3a ist die Grundlage und kommt zuerst; 3b baut darauf auf und kann jederzeit abgeschaltet oder komplett neu erzeugt werden.

#### 3a – Exakte Suche


- **Chunks:** Teilen an natürlichen Grenzen (Seite, Absatz, Tabelle, Mailzitat, Anhang), ca. 400–600 Tokens; Logik aus dem alten `chunks.py`. Kein LLM nötig.
- **Embeddings:** bge-m3 lokal auf dem Laptop (4 GB GPU reicht), Cache je Text-Hash, Vektoren in Qdrant auf dem Laptop. Kein LLM nötig; das Embedding-Modell muss vor dem ersten Lauf feststehen, ein Wechsel heißt alles neu rechnen.
- **Beziehungen:** Ein LLM liest jedes Dokument und schreibt Beziehungen als JSON, z. B. „Schreiben A *antwortet auf* Schreiben B“, „Vertrag *gehört zu* Versicherung X“, „Bescheid *setzt Frist bis* Datum“. Personen und Organisationen kommen fest aus den Aliasen von Modul 2, damit keine neuen Dubletten entstehen. Speicher: als Links in den OKF-Seiten, zusätzlich eine Graph-Datenbank auf dem Laptop nur falls nötig. LightRAG selbst ist als Werkzeug für diesen Schritt eine Option, die man gegen eine eigene schlanke Lösung testen kann.
- **Belege:** Jede Beziehung trägt die wörtliche Textstelle und die Seite, aus der sie stammt. Ohne Beleg wird sie nicht gespeichert.
- Unsichere oder widersprüchliche Beziehungen → „Prüfen“.

#### 3b – Themen-Wiki (nach Karpathy „LLM Wiki“)

**Idee:** Andrej Karpathy beschreibt in seinem „LLM Wiki“ ([Gist](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)) einen Gegenentwurf zum reinen RAG: Statt bei jeder Frage wieder lose Textstücke zu suchen, pflegt ein LLM eine fortlaufende Sammlung von Markdown-Seiten, in der das Wissen aus den Quellen schon zusammengeführt ist. Es gibt drei Schichten: die **Rohquellen** (werden nie verändert), das **Wiki** (schreibt das LLM) und eine **Regeldatei**, die festlegt, wie das Wiki aufgebaut ist. Dazu drei Tätigkeiten: **Einpflegen** (neue Quelle → betroffene Seiten fortschreiben), **Fragen** (Antwort aus dem Wiki) und **Aufräumen** (Widersprüche, veraltete Aussagen, tote Links finden). Das passt fast genau auf diesen Plan: Die Rohquellen sind `originale/` und die `.md` aus Modul 1, `index.md` und `log.md` gibt es durch OKF schon, und das Wiki ist dein **Themen-Gedächtnis** (wie bei Tagesbuddy).

**Warum zusätzlich und nicht statt 3a:** Ein Wiki ist eine Zusammenfassung, und beim Zusammenfassen formuliert ein LLM um. Bei Beträgen, Daten, Fristen, IBAN und Vertrags- oder Aktenzeichen darf aber nichts umformuliert werden. Deshalb bleibt die exakte Suche mit Belegen die verlässliche Quelle für Einzelwerte; das Wiki liefert den Überblick („Was läuft bei meinen Versicherungen 2024, was ist offen, was hat sich geändert?“) und führt über seine Links zu den Originalen.

**Aufbau:**
```
Ablage/
  wiki/
    index.md                    OKF-Liste aller Wiki-Seiten
    regeln.md                   die „Regeldatei“: Aufbau der Seiten, Stil, was nie umformuliert wird
    2024/
      Versicherungen-2024.md    type: Thema, eine Seite je Thema und Jahr
      Behörden-2024.md
    Versicherungen.md           Überblick über alle Jahre (verlinkt die Jahresseiten)
```
Jede Wiki-Seite ist ein OKF-Konzept (`type: Thema`) mit festen Abschnitten, z. B. *Überblick*, *Verträge und Konten*, *Verlauf* (nach Datum), *Offen / Fristen*, *Widersprüche*, *Notizen*. Der Abschnitt `# Notizen` gehört dir und wird nie überschrieben, wie bei den Dokumenten.

**Regeln, damit das Wiki nichts verfälscht:**
1. **Jede Aussage hat einen Link** auf das Dokument (und die Seite), aus dem sie stammt. Aussagen ohne Link werden beim Schreiben verworfen.
2. **Exakte Werte schreibt nicht das LLM, sondern das Programm.** Das LLM setzt nur einen Platzhalter auf einen normalisierten Wert aus Modul 2 (`x-doku-werte`), z. B. `{{wert:a1b2c3#4}}`; das Programm füllt ihn mit dem Wert und dem Link zur Fundstelle. Steht danach im Fließtext trotzdem ein Betrag, Datum oder eine Nummer, die es in den Werten der verlinkten Dokumente nicht gibt, kommt die Seite nach „Prüfen“.
3. **Personen und Organisationen** kommen aus den Aliasen von Modul 2 und werden auf deren Seiten verlinkt.
4. **Das LLM ändert nur die Seiten, die ein neues Dokument betrifft**, und schreibt in `log.md`, welche Seite es wegen welchen Dokuments geändert hat. Die Ablage steht ohnehin in einem lokalen Git, also ist jede Änderung nachvollziehbar und zurückholbar.
5. **Das Wiki ist abgeleitet.** Es lässt sich jederzeit aus den Dokumenten neu erzeugen, z. B. nach einem Modellwechsel. Deine Notizen und Korrekturen bleiben dabei erhalten.

**Ablauf:**
- *Einpflegen:* Nach jedem Lauf von 3a sammelt das Programm die neuen Dokumente je Thema und Jahr. Das LLM bekommt die bisherige Wiki-Seite, die neuen Dokumente mit ihren Werten und Beziehungen sowie `regeln.md` und schreibt die Seite fort. Läuft als Stapel, z. B. nachts; bei ca. 10 Dokumenten pro Tag sind das wenige Seiten.
- *Aufräumen:* Einmal pro Woche prüft ein Lauf alle Seiten: tote Links, Aussagen ohne Beleg, Werte, die nicht zu den Dokumenten passen, Widersprüche zwischen Dokumenten (z. B. zwei verschiedene Beiträge für denselben Vertrag), abgelaufene Fristen. Funde → „Prüfen“.
- *Fragen (Modul 4):* Überblicksfragen beantwortet zuerst das Wiki; sobald es um einen genauen Wert geht, holt Modul 4 ihn über die exakte Suche aus dem Originaltext.

**Modell:** Ein gutes Wiki braucht ein starkes Modell. Es muss viele Dokumente gleichzeitig im Blick behalten, Zusammenhänge über Monate erkennen und eine bestehende Seite sauber fortschreiben statt sie neu zu erfinden. Der Modelltest auf dem Laptop (06.12.2026, 30 Altdokumente) hat gezeigt, dass `qwen3:4b-instruct-2507` für die Auswertung einzelner Dokumente gut reicht (31 s je Dokument, 100 % gültiges JSON, 90 % wörtliche Belege). Für das Wiki reicht ein 4B-Modell aber vermutlich nicht; dokumentübergreifende Aufgaben wurden noch nicht getestet. Das Wiki läuft deshalb auf dem Gaming-PC mit dem größten Modell, das dort stabil läuft (30B-A3B, 35B-A3B oder 125B über Colibri). Weil es nachts als Stapel läuft, ist Geschwindigkeit zweitrangig.

**Vorbereitet am 11.12.2026 (Fassung 3.7): alles außer dem starken Modell.** Der Gaming-PC fehlt noch; das Programm steht und ist an künstlichen Daten getestet. Mit einem anderen Modell ist es nur eine Zeile in `config.toml`.

##### Themenliste

Die Wiki-Themen sind die Themen von Modul 1 (`themen.toml`): Versicherungen, Behörden, Finanzen, Wohnung, Auto, Gesundheit, Arbeit, Verträge und jedes Thema, das du dort neu anlegst. „Unsortiert“ bekommt keine Seite; Dokumente ohne Jahr auch nicht. Wird ein Dokument umsortiert, wandert es beim nächsten Wiki-Lauf auf die andere Seite (beide Seiten werden neu erzeugt). Mit `themen = [...]` in `[wiki]` lässt sich das Wiki auf einige Themen beschränken.

##### Seitenaufbau

```
Ablage/wiki/
  index.md                     Liste aller Seiten (ohne type, wie jede index.md)
  regeln.md                    type: Regeln. Die Regeldatei: geht wörtlich in jeden Prompt, du darfst sie ändern
  Versicherungen.md            type: Thema. Überblick über alle Jahre (ohne LLM aus den Jahresseiten zusammengestellt)
  2024/Versicherungen-2024.md  type: Thema. Eine Seite je Thema und Jahr
```

Jede Jahresseite hat fünf feste Abschnitte, dazu deine Notizen:

| Abschnitt | Inhalt |
|---|---|
| Überblick | 2 bis 6 Sätze: worum ging es, wer schrieb, was war wichtig |
| Verträge und Konten | je Vertrag, Konto, Fahrzeug, Aktenzeichen eine Aussage mit Nummer und Beitrag |
| Verlauf | je Vorgang eine Aussage, nach Datum sortiert (Datum setzt das Programm aus dem Dokument) |
| Offen / Fristen | was noch aussteht, nur wenn die Dokumente es nahelegen |
| Widersprüche | was nicht zusammenpasst (zwei Beiträge für denselben Vertrag, Mahnung trotz Zahlung …) |
| `# Notizen` | gehört dir, wird nie überschrieben |

Jede Aussage endet mit Links auf ihre Quellen (Datum des Dokuments, Link auf die `.md`, von dort zum Original). Kopf der Seite: `type: Thema`, `sources` (alle eingepflegten Dokumente), `x-doku-thema`, `x-doku-jahr`, `x-doku-wiki` (Anzahl Dokumente, noch offen, Prüfen, verworfene Aussagen ohne Quelle), `status: draft`, solange etwas zu prüfen ist.

##### Wie die Kernregel umgesetzt ist

- **Das LLM antwortet nicht mit Fließtext, sondern mit JSON:** je Abschnitt eine Liste von Aussagen mit `text` und `quellen`. So kann das Programm jede Aussage einzeln prüfen.
- **Kurze Kürzel statt langer IDs:** Im Prompt heißen die Dokumente `D1`, `D2` …, ihre Werte aus Modul 2 `{{D3.W2}}` (mit Art und Normalwert zur Orientierung) und die Beteiligten aus den Aliasen `{{A1}}`. Lange Hex-IDs schreibt ein Modell leicht falsch ab. Das Programm übersetzt die Antwort in eine **Rohfassung** mit echten IDs (`{{wert:<Dokument-ID 12>#2}}`, `{{akteur:organisationen/…}}`) und speichert sie in `doku.sqlite`.
- **Einfüllen:** Beim Schreiben der Seite setzt das Programm jeden Wert frisch aus Modul 2 ein (Betrag `1.234,50 EUR`, Datum `14.03.2024`, Kennung wie normalisiert), jeweils als Link auf das Dokument. Korrigierst du einen Wert in Modul 2, steht nach `doku wiki --schreiben` (oder dem nächsten Wiki-Lauf) der korrigierte Wert im Wiki, ohne LLM.
- **Prüfen:** Aussagen ohne gültige Quelle werden verworfen (gezählt). Nach „Prüfen“ (Reiter „Wiki“, Hinweis im Reiter „Prüfen“) kommen: ein Betrag, Datum oder eine Nummer ab fünf Ziffern im Text, der in den Werten der verlinkten Dokumente nicht vorkommt; ein Platzhalter auf einen unbekannten Wert oder Beteiligten; ein Wert, der in Modul 2 noch unklar ist. Entscheidung je Aussage: „stimmt“ oder „Aussage entfernen“; sie gilt, solange die Aussage gleich lautet.
- **Einpflegen und Wiederaufnahme:** Je Seite merkt sich das Programm, welche Dokumente mit welchem Stand eingepflegt sind. Neue Dokumente werden in Stapeln (Standard bis 12 Dokumente bzw. 40 000 Zeichen) fortgeschrieben: Das Modell bekommt die bisherige Seite (in Kürzeln), Kopfzeilen der bekannten und den Text der neuen Dokumente. Nach jedem Stapel wird gespeichert; ein Abbruch verliert höchstens einen Stapel. Ändert sich ein schon eingepflegtes Dokument, das Modell oder `regeln.md`, wird die Seite neu erzeugt.

##### Befehle

```bash
uv run doku wiki --plan                                   # Seitenplan, nur Anzahlen, ohne LLM
uv run doku wiki --prompt --thema Versicherungen --jahr 2024   # Prompt ansehen (arbeit/wiki/), ohne LLM
uv run doku wiki --thema Versicherungen --jahr 2024       # eine Seite erzeugen/fortschreiben
uv run doku wiki                                          # alle Seiten (Stapel, z. B. nachts per doku-wiki.timer)
uv run doku wiki --neu --thema Auto                       # Seiten ganz neu erzeugen
uv run doku wiki --schreiben                              # nur neu einfüllen (nach Korrekturen), ohne LLM
uv run doku wiki --modell qwen3:30b-a3b-instruct-2507 --url http://100.116.246.122:11434/v1   # anderes Modell
```

Der Wiki-Lauf hat eine eigene Sperre (`arbeit/wiki.lock`) und ein eigenes Protokoll (`arbeit/wiki.log`, nur Anzahlen) und läuft unabhängig von `doku lauf`, weil er ein anderes Modell auf einem anderen Rechner nutzt.

##### Seitenplan aus den vorhandenen Daten

Stand 11.12.2026 (nur Anzahlen, `doku wiki --plan` auf dem Laptop): **40 Jahresseiten und 8 Überblicksseiten** aus 1037 Dokumenten, dazu 163 Dokumente ohne Seite (Unsortiert oder ohne Jahr). Ein vollständiger Erstlauf braucht **113 LLM-Aufrufe** (Stapel von bis zu 12 Dokumenten).

| Thema | Jahresseiten | Dokumente | LLM-Aufrufe |
|---|---:|---:|---:|
| Finanzen | 4 | 418 | 38 |
| Verträge | 6 | 269 | 27 |
| Versicherungen | 12 | 152 | 19 |
| Behörden | 6 | 85 | 11 |
| Gesundheit | 4 | 65 | 8 |
| Auto | 4 | 22 | 5 |
| Wohnung | 2 | 17 | 3 |
| Arbeit | 2 | 9 | 2 |
| **Summe** | **40** | **1037** | **113** |

Die Dokumente ballen sich stark: 2026 hat 739, 2025 hat 209, alle anderen Jahre zusammen 89 (davon 6 mit Datum 2027, vermutlich Zukunftsdaten, die über „Prüfen“ laufen). Größte Seiten: Finanzen 2026 (362 Dokumente, 31 Aufrufe), Verträge 2026 (187 / 16), Verträge 2025 (73 / 7), Behörden 2026 (64 / 6), Versicherungen 2025 (59 / 5).

**Folgerung:** Die meisten Seiten sind klein. Finanzen 2026 und Verträge 2026 sind für eine Seite zu groß: 31 Mal fortschreiben lässt die Seite wachsen, und Kontoauszüge oder Abrechnungen ergeben viele gleichförmige Aussagen. Vorschlag nach dem Test: Diese beiden Seiten je Vertrag/Konto unterteilen (offene Frage 4) oder Gleichförmiges (monatliche Kontoauszüge) im Verlauf zusammenfassen lassen. Für den Test selbst spielt das keine Rolle.

**Trockenlauf mit `qwen3:4b-instruct-2507` (Laptop, nur Ablauf):** Seite Versicherungen 2027 (3 Dokumente), 91 Sekunden, gültiges JSON, Seite geschrieben, OKF sauber. 9 Aussagen, keine ohne Quelle. Aber: Nur die 3 Aussagen unter „Verträge und Konten“ nutzten Platzhalter, und **4 Aussagen enthielten selbst geschriebene Werte**, die das Programm nach „Prüfen“ gelegt hat. Der Ablauf funktioniert also, und die Prüfung greift; das kleine Modell hält die Platzhalterregel aber nicht zuverlässig ein (44 % Verstöße statt Ziel unter 5 %). Das bestätigt die Annahme, dass das Wiki ein stärkeres Modell braucht.

##### Testplan auf dem Gaming-PC (2 bis 3 Themen)

**Voraussetzungen:** RAM-Fehler behoben (memtester ohne Fehler), Ollama auf dem Gaming-PC über Tailscale erreichbar (`OLLAMA_HOST=0.0.0.0`) und das Modell mit großem Kontext angelegt, sonst schneidet Ollamas OpenAI-Schnittstelle bei 4096 Tokens ab:

```bash
printf 'FROM qwen3:30b-a3b-instruct-2507-q4_K_M\nPARAMETER num_ctx 32768\nPARAMETER temperature 0\n' > Modelfile
ollama create doku-wiki-30b -f Modelfile
```

**Seiten:** drei Jahresseiten mit unterschiedlicher Größe: **Versicherungen 2025** (59 Dokumente, 5 Aufrufe: Verträge, Beiträge, Fortschreiben über mehrere Stapel), **Behörden 2026** (64 Dokumente, 6 Aufrufe: Bescheide und Fristen) und eine kleine Seite aus **Auto** (eine Jahresseite mit ca. 5 bis 15 Dokumenten, für Fahrzeug, Kennzeichen und Stammdaten). Zusammen ca. 12 LLM-Aufrufe je Modell.

**Kandidaten:** 1. Qwen3-30B-A3B-Instruct (lief schon: 27 Tokens/s, ca. 9,4 GB VRAM), 2. Qwen3.6-35B-A3B (Download scheiterte bisher am RAM-Fehler), 3. optional das 125B-Modell über Colibri, wenn es stabil läuft. Zum Vergleich der kleine `qwen3:4b-instruct-2507` vom Laptop.

**Ablauf:**
1. **Referenz vorab (du, ca. 15 Minuten je Seite):** Für jede Testseite drei bis fünf Dinge notieren, die unbedingt drinstehen müssen (z. B. „Beitragserhöhung Kfz im März“, „Frist Einspruch Steuerbescheid“), dazu ein bekannter Widerspruch, falls es einen gibt.
2. **Prompt prüfen:** `doku wiki --prompt …` für jede Seite; Größe ansehen (Zeichen / 3,5 ≈ Tokens, muss mit Antwort unter den Kontext passen).
3. **Vergleichslauf:** `uv run python werkzeuge/wiki_vergleich.py --url http://100.116.246.122:11434/v1 --modell doku-wiki-30b --modell doku-wiki-35b --seite Versicherungen:JJJJ --seite Behörden:JJJJ --seite …`. Je Modell landen unter `arbeit/wikitest/<modell>/` die Seiten, `kennzahlen.json` (Aussagen, verworfen, Prüfen-Funde nach Grund, Sekunden) und `bewertung.csv`.
4. **Einpflegen testen:** dieselbe größte Seite einmal mit `dok_je_stapel = 30` (in einem Zug) und einmal mit `dok_je_stapel = 4` (in mehreren Schritten fortgeschrieben). Die zweite Fassung darf nicht schlechter sein und keine Aussagen verlieren.
5. **Bewerten (du):** in `bewertung.csv` je Aussage `richtig`, `falsch` oder `unvollständig`; Referenzpunkte aus Schritt 1 abhaken. Dann `wiki_vergleich.py --auswerten`.

**Bewertung und Entscheidung:**

| Kriterium | Ziel |
|---|---|
| Aussagen richtig (inhaltlich, Quelle passt) | mindestens 90 % |
| Referenzpunkte gefunden | alle Pflichtpunkte, Fristen vollständig |
| Platzhaltertreue: Funde „Wert im Text ohne Platzhalter“ | unter 5 % der Aussagen |
| Aussagen ohne Quelle (verworfen) | unter 5 % |
| Widersprüche | bekannter Widerspruch erkannt, keine erfundenen |
| Laufzeit | unter 30 Minuten je Seite (nachts unkritisch) |
| Fortschreiben in Stapeln | gleichwertig zum Bau in einem Zug |

Das kleinste Modell, das alle Ziele erreicht, wird in `config.toml` `[wiki]` eingetragen. Danach Altbestand einmal komplett (`doku wiki`, je nach Modell ein bis mehrere Nächte), dann `doku-wiki.timer` (2 Uhr nachts) einschalten. Erreicht keines die Ziele, bleibt das Wiki aus und die Suche (3a) allein.


**Ergebnis von Modul 3:** Chunks, Embeddings und Beziehungen mit Belegen für exakte Treffer, dazu ein Themen-Wiki je Thema und Jahr mit Links auf die Originale.

### Später

- **Modul 4 – Abfrage:** Fragen an die Dokumente, Hybrid-Suche (Vektor + Volltext, Reranker), Antwort mit Quellen über Colibri. Überblicksfragen zuerst aus dem Themen-Wiki (3b), genaue Werte immer aus der exakten Suche (3a).
- **Option – Google Drive (Tagesbuddy) als zweite Quelle:** Tagesbuddy sortiert schon Dokumente automatisch in eine Ablage in Google Drive. Diese Ablage kann später neben dem NAS als zusätzliche Quelle angebunden werden (nur lesen, z. B. per `rclone`-Spiegel nach `originale/drive/`). Das Thema, das Tagesbuddy vergeben hat, geht als Vorschlag in die Sortierung ein (Stufe 5) und zählt wie ein starker Stichworttreffer. Gleiche Dateien in beiden Quellen erkennt der SHA-256 als Dublette. „Prüfen“ bleibt dabei an einer Stelle, in der Weboberfläche; in Drive gibt es keinen eigenen Prüfen-Ordner, weil OCR-, Feld- und Werteprobleme erst in doku-rag erkannt werden.
- **Option – Kensaku als Schnellsuche über die Ablage:** [Kensaku](https://github.com/yjid/kensaku) ist eine freie Desktop-Dateisuche (MIT-Lizenz, Windows, macOS, Linux als `.AppImage`/`.deb`/`.rpm`). Laut README arbeitet sie nur lokal, indiziert ausgewählte Ordner fortlaufend, sucht nach Dateinamen, Textinhalt und Bedeutung (semantische Suche), liest PDF, Office- und Textdateien, hat OCR (PP-OCRv6, wahlweise Tesseract) und bietet über `kensaku-cli mcp` eine MCP-Schnittstelle (standardmäßig nur lesend), sodass auch ein Agent darin suchen kann.
  - **Einsatz:** auf dem Laptop, beobachteter Ordner ist nur `~/doku/Ablage` (die fertigen `.md` aus Modul 1, dazu bei Bedarf `originale/`). Sie läuft **parallel** neben der Pipeline und liest nur; sie schreibt nichts in die Ablage und nichts in `doku.sqlite`.
  - **Was sie nicht ersetzt:** Kensaku vergibt keine Indexfelder (Absender, Empfänger, Datum, Betreff), führt keine „Prüfen“-Liste, kennt keine Normalisierung oder Aliase, findet keine Beziehungen mit Belegen und pflegt kein Themen-Wiki. Modul 1 (Umwandlung, Sortierung, OCR, Prüfen) und Modul 3 (exakte Suche, Beziehungen, Wiki) bleiben genau wie geplant. Kensaku ist ein bequemes „schnell mal etwas finden“, bis Modul 3 und 4 stehen, und danach eine zweite Suche zum Gegenprüfen.
  - **Nicht belegt, vor Nutzung kurz testen:**
    1. **Deutsche OCR:** Das README nennt ausdrücklich nur Chinesisch, Japanisch und Koreanisch und allgemein lateinische Schrift; Deutsch (Umlaute, ß, Amtsdeutsch) ist nicht belegt. Für die `.md`-Dateien spielt das kaum eine Rolle, weil Modul 1 die OCR schon macht. Nur wenn Kensaku auch `originale/` durchsuchen soll, an fünf bis zehn deutschen Scans prüfen.
    2. **Servertauglichkeit:** Kensaku ist eine Desktop-App; ein Betrieb ohne Bildschirm (headless, als Dienst) ist im README nicht beschrieben. Es gibt `kensaku-cli` (`search`, `state`, `serve` nur auf localhost mit Token), ob das ohne laufende Oberfläche dauerhaft indiziert, ist offen. Auf dem Laptop mit Desktop ist das unkritisch; für einen Betrieb als Dienst erst testen.
    3. **Mails (`.eml`):** im README nicht als Format genannt. Für die Ablage egal, weil Mails dort schon als `.md` liegen.
    4. **Semantische Suche auf Deutsch:** Das verwendete Modell nennt das README nicht; an ein paar deutschen Suchfragen gegen die Ablage prüfen.
  - **Test (ca. eine Stunde):** AppImage auf dem Laptop installieren, nur `~/doku/Ablage` (bzw. bis Modul 1 läuft: einige Testdateien) als Ordner eintragen, zehn typische Suchen (Name, Betrag, Vertragsnummer, „Kündigung Kfz-Versicherung“) und einen MCP-Aufruf ausprobieren. Taugt es nicht, wird es einfach wieder entfernt; der Plan hängt nicht davon ab.
- **Option – getrennte Anlage-PDFs:** falls doch einmal Brief und Anlage als zwei Dateien kommen: Vorschläge und Bestätigung in „Prüfen“.

### Bewertung: kleines oder großes LLM für Modul 3?

| Aufgabe | braucht LLM? | Empfehlung |
|---|---|---|
| Chunks | nein | Regeln |
| Embeddings | nein (Embedding-Modell) | bge-m3 auf dem Laptop |
| Beziehungen | ja | siehe unten |
| Themen-Wiki (3b) | ja, stark | größtes stabiles Modell auf dem Gaming-PC, nachts als Stapel; 4B reicht vermutlich nicht |
| (Modul 2) Normalisierung, Aliase | kaum | Regeln; kleines Modell für Zweifelsfälle reicht |

**Kleines Modell** (Qwen3-30B-A3B-Instruct oder Qwen3.6-35B-A3B, Mixture-of-Experts mit ca. 3 B aktiven Parametern): LightRAG nennt Qwen3-30B-A3B-Instruct als „vernünftiges Minimum“ für die Beziehungsextraktion und empfiehlt dafür ein Modell **ohne Denkmodus**. In int4 ca. 18–20 GB, passt in 11 GB VRAM + RAM des Gaming-PCs und läuft dort zügig. Gut bei klaren Fakten (wer, was, wann, Betrag, Frist), schwächer bei indirekten Bezügen über mehrere Schreiben hinweg und bei langen, unordentlichen Dokumenten.

**Großes Modell** (Qwen3.8-Flash-Next 125B int4): Die Gewichte haben in int4 rund 60+ GB und passen damit nicht in 32 GB RAM + 11 GB VRAM. Es läuft nur, wenn Colibri Teile von der SSD nachlädt; das ist möglich, aber deutlich langsamer (nicht gemessen). Erwartbar bessere Qualität bei indirekten Beziehungen, Deutsch in Amtssprache und sauberem JSON.

**Einschätzung:** Bei ca. 10 Dokumenten pro Tag fällt die Geschwindigkeit kaum ins Gewicht. Selbst 10 Minuten pro Dokument sind unter 2 Stunden pro Tag; der Altbestand (ca. 1100 Dokumente) wäre dann in gut einer Woche Dauerlauf durch. Weil Qualität wichtiger ist als Zeit, spricht viel für das **große Modell für die Beziehungen**, vorausgesetzt, es läuft auf dem PC stabil. Entscheiden sollte aber eine Messung, nicht die Annahme:
1. 30 typische Dokumente auswählen, Beziehungen von dir in „Prüfen“ als Referenz bestätigen.
2. Beide Modelle mit demselben Prompt laufen lassen; messen: richtige/falsche/fehlende Beziehungen, JSON-Fehler, Minuten pro Dokument.
3. Ist das große Modell spürbar besser und schafft ein Dokument in vertretbarer Zeit (z. B. unter 15 Minuten), nimmt Modul 3 das große; sonst das kleine, und „Prüfen“ fängt die Lücken auf.

Das Modell bleibt in jedem Fall über `config.toml` austauschbar (`base_url` + `model`), sodass ein späteres, besseres Modell nur eine Konfigurationsänderung ist. Für die Antworten in Modul 4 empfiehlt LightRAG ohnehin das stärkere Modell.

## 12. Entscheidungen und offene Fragen

**Beantwortet am 05.12.2026**

| Nr. | Frage | Entscheidung |
|---|---|---|
| 1 | NAS-Zugang, Menge | SMB: `smb://ls220d692/local/share/inbox` (NAS `ls220d692`, Freigabe `local`, Ordner `share/inbox`), ca. 10 Dokumente pro Tag. Ein Lauf pro Stunde reicht. |
| 2 | Briefe mit Anlagen | Kein Namensmuster; Anlagen sind in der Regel Teil derselben PDF → eine PDF = eine `.md`. |
| 3 | Startliste Themen | Versicherungen, Behörden, Finanzen, Wohnung, Auto, Gesundheit, Arbeit, Verträge (dazu `Unsortiert`). |
| 4 | Jahr | nach Dokumentdatum. |
| 5 | Ort der Ablage | nur auf dem Laptop: `~/doku/Ablage`. Keine Kopie auf das NAS; das NAS wird nur gelesen. |
| 6 | Werbung/Newsletter | ignorieren (keine `.md`), im Reiter „Ignoriert“ sichtbar und zurückholbar. |
| 7 | Repository | `doku-rag` (privat) ist angelegt. Die Ablage selbst kommt nicht auf GitHub; für ihren Verlauf reicht ein lokales Git. |
| 8 | Typnamen | deutsch: `Brief`, `E-Mail`. |
| 9 | Original-PDFs im Vault | in Ordnung. |
| 10 | Nachbearbeitung | alles Unsaubere in „Prüfen“ (Human-in-the-loop) für alle Module; Oberfläche im Stil von LightRAG. |
| 11 | Modulaufteilung | 1 Umwandlung, 2 Normalisierung + Aliase, 3 Chunks + Embeddings + Beziehungen, danach Abfrage und Themengedächtnis. (Am 07.12. geändert, siehe Nr. 12.) |

**Beantwortet am 07.12.2026**

| Nr. | Frage | Entscheidung |
|---|---|---|
| 12 | Wiki nach Karpathy | Ja, als Ergänzung: Modul 3 hat zusätzlich zur exakten Suche (3a) ein Themen-Wiki je Thema und Jahr (3b). Das ersetzt das bisherige Modul 5 „Themengedächtnis“. Module 1 und 2 bleiben unverändert. |
| 13 | Zuschnitt der Wiki-Seiten | je Thema und Jahr (z. B. „Versicherungen 2024“), dazu je Thema eine Überblicksseite über alle Jahre. |
| 14 | Google Drive / Tagesbuddy | NAS bleibt Hauptquelle; die Drive-Ablage von Tagesbuddy kommt später als Option für eine zweite Quelle dazu (Abschnitt 11, „Später“). „Prüfen“ bleibt nur in der Weboberfläche. |

**Beantwortet am 08.12.2026**

| Nr. | Frage | Entscheidung |
|---|---|---|
| 15 | Kensaku | Ja, als optionale, parallele Schnellsuche über `~/doku/Ablage` auf dem Laptop (nur lesend). Ersetzt weder Modul 1 noch Modul 3 (keine Felder, keine Prüfen-Liste, keine Beziehungen, kein Wiki). Deutsche OCR und Betrieb ohne Desktop sind im README nicht belegt und werden vor der Nutzung kurz getestet (Abschnitt 11, „Später“). |

**Beantwortet am 11.12.2026**

| Nr. | Frage | Entscheidung |
|---|---|---|
| 16 | Wissensmanifest | Ja: Stammdaten als TOML in `~/doku/stammdaten.toml` (nicht im Git), Reiter „Einstellungen“, Einbindung in Modul 2, 3a und Graph (Abschnitt 11, „Stammdaten“). |

**Noch offen**

1. **NAS-Konto:** am besten ein eigenes Konto mit **nur Leserechten** auf `share/inbox`. Der Name `ls220d692` deutet auf eine Buffalo LinkStation LS220D hin; dort beim Einrichten prüfen, welche SMB-Version das NAS kann (beim Mounten ggf. `vers=2.0` angeben).
2. **LLM für Modul 3:** wird per Messung entschieden (Abschnitt 11), sobald Modul 2 steht.
3. **Modell für das Themen-Wiki:** Test an drei Seiten nach dem Testplan (Abschnitt 11, 3b), sobald der Gaming-PC stabil läuft. Das 4B-Modell scheidet nach dem Trockenlauf vom 11.12. aus.
4. **Eigene Wiki-Seiten für einzelne Verträge:** ob z. B. die Kfz-Versicherung zusätzlich zur Seite „Versicherungen 2024“ eine eigene Seite bekommt. Dringlich für Finanzen 2026 (362 Dokumente) und Verträge 2026 (187), siehe Seitenplan.
5. **Kensaku-Test:** deutsche Suche, semantische Treffer und MCP an der Ablage prüfen (ca. eine Stunde, Abschnitt 11).
