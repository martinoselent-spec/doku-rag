# doku-rag – Plan Modul 1: Dokumente in Markdown umwandeln

Stand 05.12.2026, Fassung 3.3 (Antworten auf die offenen Fragen eingearbeitet, NAS-Pfad, Anlagen vereinfacht). Noch kein Code, nur Plan zur Besprechung.

**Neu gegenüber Fassung 2:** Wir fangen klein an. Modul 1 macht nur eines: Schreiben und E-Mails vom NAS in saubere, sortierte Markdown-Dateien umwandeln. Keine Suche, keine Embeddings, kein LLM. Der bisherige Hybrid-/RAG-Plan wird zu späteren Modulen (Abschnitt 11).

**Neu in 3.1:** Die `.md`-Dateien folgen von Anfang an dem **Open Knowledge Format (OKF) v0.3** (ursprünglich Google, Spezifikation: [SPEC.md](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md)). Die `Ablage/` ist ein OKF-Bundle und zugleich ein Obsidian-Vault. Betroffen sind die Abschnitte 2, 4, 5, 6, 8 und 10.

## 1. Ziel von Modul 1

- **Eingang:** ein Verzeichnis auf dem NAS mit durchsuchbaren PDFs, Scans und `.eml`-Dateien (mit und ohne PDF-Anhang).
- **Ausgang:** auf dem Laptop ein Ordner mit `.md`-Dateien, sortiert nach **Jahr / Thema**, mit einer **Index-Datei pro Ordner**.
- **Originale bleiben unverändert.** Das NAS wird nur gelesen und auf den Laptop gespiegelt.
- **OCR ist eingebaut** für Scans ohne Text, defekte und schlechte PDFs.
- **Was nicht klappt, wird markiert** und in einer kleinen Weboberfläche angezeigt. Du bearbeitest nach und pflegst wieder ein. Anhänge bleiben dabei sicher beim richtigen Schreiben.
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
        ├─ nacharbeit/   deine korrigierten Fassungen, je Dokument ein Unterordner
        └─ Jahr/Thema/   *.md (OKF-Konzepte) + index.md + Übersicht.md
            ▲
   Stufen (Batch, jederzeit wiederholbar):
     2 erkennen     Dateityp per Magic Bytes, SHA-256 = Dokument-ID
     3 lesen        PDF-Text je Seite, OCR wo nötig; Mail zerlegen, Anhänge lesen
     4 felder       Absender, Empfänger, Datum, Betreff bestimmen
     5 sortieren    Jahr + Thema per Regeln, sonst „Unsortiert“
     6 schreiben    .md erzeugen (atomar), index.md + Übersicht.md der betroffenen Ordner, log.md
   Weboberfläche (localhost / Tailscale): Fehler, Unsortiert, Nachbearbeitung
```

Ein Aufruf `doku lauf` macht alle Stufen nacheinander. Ein systemd-Timer startet ihn stündlich (bei ca. 10 Dokumenten pro Tag reicht das). Am Ende eines Laufs wird die `Ablage/` per `rsync` einseitig in einen eigenen Zielordner auf dem NAS kopiert, nie in den Quellordner.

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
| Weboberfläche | FastAPI + einfache HTML-Seiten (Jinja), kein JavaScript-Framework | Flask | neu |

Paketverwaltung mit `uv` wie im alten Projekt.

## 4. Datenfluss im Detail

**1 Spiegeln.** `rsync` kopiert neue und geänderte Dateien nach `Ablage/originale/`. Der Spiegel liegt bewusst im Bundle: Nach OKF darf ein Link nur auf Dateien innerhalb des Bundles zeigen, sonst gilt er als extern. So öffnen Obsidian und andere OKF-Leser das Original-PDF direkt. Gelöschte Dateien auf dem NAS werden im Spiegel **nicht** gelöscht, sondern in der Datenbank als „auf NAS verschwunden“ markiert. Ist das NAS nicht erreichbar oder das Verzeichnis leer, bricht der Lauf ab, ohne etwas als verschwunden zu markieren (Schutz aus `ueberwachung.py`).

**2 Erkennen.** Für jede Datei: SHA-256 berechnen, Typ per Magic Bytes. Gleicher Hash an zwei Orten = ein Dokument (Dublette wird im Index vermerkt, nicht doppelt abgelegt). Systemdateien (`Thumbs.db`, `.DS_Store`, `@eaDir` …) werden übersprungen. Andere Typen (Word, Bilder) bekommen den Code `unsupported` und erscheinen in der Fehlerliste.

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
| `unsupported` | kein PDF und keine Mail | Fehlerliste, nicht abgelegt |
| `empty` | Datei 0 Byte | Fehlerliste |
| `corrupt` | PDF/Mail nicht lesbar | Fehlerliste |
| `truncated` | PDF abgeschnitten (`%%EOF` fehlt) | gelesener Teil wird abgelegt, Markierung |
| `encrypted` | PDF mit Passwort | Fehlerliste |
| `no_text` | auch nach OCR kein brauchbarer Text | Fehlerliste |
| `ocr_low` | OCR-Konfidenz unter Schwelle (z. B. 60 %) | abgelegt, aber in der Liste „Nachbearbeiten“ |
| `attachment_failed` | ein Anhang einer Mail scheitert | Mail wird abgelegt, Anhang mit Platzhalter und Status `fehler` |
| `fields_missing` | Datum/Absender/Betreff nicht erkannt | abgelegt (ggf. Unsortiert), Liste „Prüfen“ |
| `too_large` | über Größengrenze | Fehlerliste |
| `disk_full` | Platte voll | ganzer Lauf bricht ab |

Retry: Vorübergehende Fehler (NAS weg, Datei gesperrt) zählen nicht als Versuch. Fehler am Dokument zählen; nach 3 Versuchen bleibt es in der Fehlerliste, bis du es bearbeitest.

## 8. Nachbearbeiten und wieder einpflegen

Grundsatz: **Korrekturen leben auf dem Laptop, nie auf dem NAS.** Jede Korrektur hängt an der Dokument-ID (Hash), nicht am Dateinamen. So kann nichts verwechselt werden.

Möglichkeiten in der Weboberfläche je Dokument:
1. **OCR erneut** mit anderen Einstellungen (höhere DPI, Seite drehen, nur Deutsch).
2. **Korrigierte Datei hochladen** (z. B. neu gescannt, entsperrt, repariert). Sie landet in `Ablage/nacharbeit/<id>/` und wird ab dann statt des Originals gelesen. Das Original bleibt unverändert und verlinkt.
3. **Text direkt bearbeiten** (z. B. wenn gar nichts lesbar ist: Text abtippen oder nur Eckdaten eintragen).
4. **Felder korrigieren** (Absender, Empfänger, Datum, Betreff) und **Thema zuweisen**.
5. **Ignorieren** (Datei gehört nicht in die Ablage).

**Anlagen von Briefen:** Anlagen sind in der Regel Teil derselben PDF wie der Brief. Eine PDF ergibt deshalb genau eine `.md`; die Anlagenseiten stehen einfach als weitere Seiten darin und gehören damit sicher zum Brief. Eine Erkennung getrennter Anlage-PDFs gibt es in Modul 1 nicht (siehe Abschnitt 11).

**Anhänge sicher zuordnen:** Ein Anhang ist immer `Mail-ID#Nummer`. Wenn du einen gescheiterten Anhang ersetzt, lädst du ihn **auf der Seite dieser Mail beim betreffenden Anhang** hoch. Das Programm prüft, dass die ID passt, legt ihn unter `nacharbeit/<mail-id>/anhang-1.pdf` ab und erzeugt die Mail-`.md` neu. Ein freies Hochladen ohne Zuordnung gibt es nicht.

Alle Korrekturen stehen in `doku.sqlite` (Tabelle `korrekturen`) und gelten auch nach jedem Neulauf. Die `.md` wird daraus neu erzeugt. Felder und Text änderst du deshalb über die Weboberfläche. In Obsidian darfst du frei in den Abschnitt `# Notizen` schreiben und eigene Frontmatter-Schlüssel ergänzen; beides bleibt erhalten.

**Bestätigen:** Auf der Dokumentseite gibt es den Knopf „Geprüft“. Er setzt `status: stable` und trägt `verified: {by: "human:martino", at: …}` ein (OKF-Vertrauensstufe „vom Menschen geprüft“).

## 9. Weboberfläche

Klein und schlicht, läuft auf dem Laptop (`http://localhost:8080`, über Tailscale auch vom PC erreichbar, ohne Anmeldung nur im Tailnet).

| Seite | Inhalt |
|---|---|
| Übersicht | letzter Lauf, Anzahl neu / ok / Fehler / Unsortiert / zu prüfen; Knopf „Lauf starten“ |
| Fehlerliste | alle Dokumente mit Fehlercode, filterbar |
| Prüfen | Dokumente mit `fields_missing` oder `ocr_low` |
| Unsortiert | Liste mit Auswahlfeld „Thema“, mehrere auf einmal zuweisen; neues Thema anlegen |
| Ignoriert | erkannte Werbung/Newsletter; „doch ablegen“ |
| Dokument | links Original (PDF im Browser), rechts erzeugte `.md`; Felder bearbeiten, Anhänge mit Status, Aktionen aus Abschnitt 8 |
| Themen | Liste der Themen und Stichwörter (bearbeitet `themen.toml`) |

## 10. Reihenfolge der Umsetzung

1. **Gerüst:** Repository `doku-rag`, `uv`-Projekt, `config.toml`, SQLite-Schema, Befehl `doku lauf`.
2. **Spiegeln + Erkennen** mit NAS-Mount, Ausschlussliste, Schutz bei NAS-Ausfall.
3. **PDF lesen** mit Textebene, danach OCR-Logik aus dem alten `pdf.py` übernehmen. Test mit 20 echten PDFs (gute, Scans, schlechte).
4. **Mails** inkl. Anhängen und HTML-Mails. Test mit 20 echten `.eml`.
5. **Felder + Sortieren** mit Startliste `themen.toml`; messen, wie viel in `Unsortiert` landet.
6. **Schreiben**: OKF-`.md`, `index.md`, `Übersicht.md`, `log.md`, Ordnerstruktur. Dazu ein kleiner OKF-Prüfer (Frontmatter lesbar, `type` vorhanden, reservierte Namen frei, Links auflösbar), der nach jedem Lauf mitläuft. Test: Ablage in Obsidian öffnen.
7. **Weboberfläche**: zuerst Fehlerliste und Unsortiert, dann Dokumentseite mit Nachbearbeitung.
8. **Probelauf** mit ca. 100 Dokumenten, Regeln nachschärfen, dann Vollimport.

Jeder Schritt ist für sich nutzbar und testbar. Übernommener Code aus `/home/ms/Dokumentenwissen` wird vorher gesichert (`git bundle` auf eine andere Platte, die alte Platte sdb ist defekt).

## 11. Spätere Module (nur zur Einordnung)

- **Option – getrennte Anlage-PDFs:** falls doch einmal Brief und Anlage als zwei Dateien kommen: Vorschläge (gleicher Ordner, Scan-Zeitpunkt, Hinweis „Anlage(n):“ im Brief) und Bestätigung in der Weboberfläche, Anlage wird dann in die `.md` des Briefs eingebettet. Bis dahin reicht „Text direkt bearbeiten“ bzw. „Ignorieren“.
- **Modul 2 – LLM-Hilfe:** Felder und Thema für unklare Fälle per Colibri auf dem Gaming-PC (Modell austauschbar über `base_url` + `model`), nur als Vorschlag in der Weboberfläche.
- **Modul 3 – Suche und Fragen (RAG):** Chunking, Embeddings (bge-m3) und Qdrant auf dem Laptop, Antworten über Colibri. Liest die `.md` aus Modul 1.
- **Modul 4 – Themengedächtnis:** je Thema eine fortgeschriebene Zusammenfassung als zusätzliches OKF-Konzept (`type: Thema`), das auf die Dokumente verlinkt (Idee aus Fassung 2). Weil Modul 1 schon OKF schreibt, kommt hier nur etwas hinzu, nichts muss umgebaut werden.

Modul 1 ist so gebaut, dass diese Module nur die `Ablage/` und `doku.sqlite` lesen müssen.

## 12. Entscheidungen und offene Fragen

**Beantwortet am 05.12.2026**

| Nr. | Frage | Entscheidung |
|---|---|---|
| 1 | NAS-Zugang, Menge | SMB: `smb://ls220d692/local/share/inbox` (NAS `ls220d692`, Freigabe `local`, Ordner `share/inbox`), ca. 10 Dokumente pro Tag. Ein Lauf pro Stunde (oder täglich) reicht; OCR-Dauer ist bei dieser Menge kein Thema. |
| 2 | Briefe mit Anlagen | Kein Namensmuster; Anlagen sind in der Regel Teil derselben PDF → eine PDF = eine `.md`. Erkennung getrennter Anlage-PDFs nur als spätere Option. |
| 3 | Startliste Themen | Versicherungen, Behörden, Finanzen, Wohnung, Auto, Gesundheit, Arbeit, Verträge (dazu `Unsortiert`). |
| 4 | Jahr | nach Dokumentdatum. |
| 5 | Ort der Ablage | `~/doku/Ablage` auf dem Laptop **und** einseitige Kopie auf das NAS in einen eigenen Zielordner (nie in den Quellordner). |
| 6 | Werbung/Newsletter | ignorieren (keine `.md`), aber in der Weboberfläche unter „Ignoriert“ sichtbar und zurückholbar. |
| 8 | Typnamen | deutsch: `Brief`, `E-Mail`. |
| 9 | Original-PDFs im Vault | in Ordnung. |

| 7 | Repository | `doku-rag` (privat) ist angelegt. Die Ablage selbst kommt nicht auf GitHub; für ihren Verlauf reicht ein lokales Git. |

**Noch offen**

1. **Zielordner auf dem NAS** für die Kopie der Ablage, z. B. `smb://ls220d692/local/share/doku-ablage` (nicht innerhalb von `share/inbox`, sonst würde die Ablage wieder eingelesen).
2. **NAS-Konto:** am besten ein eigenes Konto, das `share/inbox` nur lesen und den Zielordner schreiben darf. Der Name `ls220d692` deutet auf eine Buffalo LinkStation LS220D hin; dort beim Einrichten prüfen, welche SMB-Version das NAS kann (beim Mounten ggf. `vers=2.0` angeben).
