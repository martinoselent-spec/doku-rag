"""doku-rag: Dokumente vom NAS in OKF-Markdown umwandeln (Modul 1), Werte und Aliase (Modul 2)."""

VERSION = "0.1"
# Erhöhen, wenn sich das Lesen (OCR/Text) ändert -> Text wird neu gelesen.
LESE_VERSION = 1
# Eigene Version für Mails: erhöhen, wenn sich das Lesen von Mails/Anhängen ändert (PDFs bleiben im Cache).
LESE_VERSION_MAIL = 2
# Erhöhen, wenn sich Felder/Sortieren/Schreiben ändern -> .md wird neu geschrieben.
SCHREIB_VERSION = 7
