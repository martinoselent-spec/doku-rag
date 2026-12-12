# Wie Mails und Anhänge in die Inbox kommen (Anweisung für den Tagesbuddy)

Ziel: Modul 1 liest jede Mail mit ihren Anhängen. Ablageort ist die NAS-Freigabe `share`, Ordner `Inbox`.

## Am besten: die Original-Mail als .eml

- Die Mail als **.eml mit eingebetteten Anhängen** speichern (Gmail: „Original anzeigen“ → „Original herunterladen“; Outlook/live.de: „Herunterladen“ bzw. „Als .eml speichern“).
- **Nicht** „E-Mail speichern“ der Samsung-Mail-App benutzen: diese Dateien nennen die Anhänge nur, ihr Inhalt ist leer (0 Byte). Daher kam „Anhang fehlt in der Mail-Datei“.
- Dateiname egal, Endung `.eml`.

## Wenn nur PDFs gehen: feste Namen

Für jede Mail eine PDF mit dem Mailtext und jeden Anhang als eigene Datei, alle mit demselben Anfang:

```
<JJJJ-MM-TT> <Absender> – <Betreff> (Mail).pdf
<JJJJ-MM-TT> <Absender> – <Betreff> – Anhang <Original-Dateiname>
```

Regeln für die Anhänge:

1. **Original-Dateiname unverändert** hinter `– Anhang ` (mit Endung, z. B. `– Anhang Scan_20261202_091329.PDF`).
2. **Datei unverändert** ablegen, so wie sie an der Mail hing: nicht neu drucken, nicht nach PDF umwandeln, nicht verkleinern. Modul 1 erkennt den Anhang am Namen und an der Größe.
3. Bilder, Word-Dateien usw. behalten ihre Endung (`– Anhang Foto.jpg`).

## Altbestand: Mails mit leeren Anhängen

Für Mails, die schon als .eml im NAS liegen (Samsung-Export), reichen **nur die Anhänge** nach dem Schema oben, ohne „(Mail).pdf“ (sonst steht die Mail doppelt in der Ablage). Beim nächsten `doku lauf` ergänzt Modul 1 die leeren Anhänge daraus und die Mail verlässt „Prüfen“, wenn sonst nichts fehlt. Eine Liste der noch fehlenden Anhänge zeigt `uv run doku anhaenge-fehlen`.
