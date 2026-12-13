---
type: Regeln
title: Regeln für das Themen-Wiki
description: Aufbau, Stil und feste Regeln der Wiki-Seiten (Modul 3b). Geht wörtlich in jeden Prompt.
tags: [wiki, regeln]
---

# Regeln für das Themen-Wiki

Diese Datei steuert, wie das Sprachmodell die Wiki-Seiten schreibt. Du darfst sie ändern; danach werden die Seiten beim nächsten Wiki-Lauf neu erzeugt. Der Teil ab „Regeln für das Modell“ geht wörtlich in den Prompt.

## Regeln für das Modell

Eine Wiki-Seite fasst alle Schreiben und E-Mails eines Themas in einem Jahr zusammen, z. B. „Versicherungen 2024“. Sie soll in einer Minute zeigen: Wer schreibt worüber, welche Verträge und Konten gibt es, was ist passiert, was ist offen, was passt nicht zusammen.

Abschnitte (Schlüssel im JSON):

- `ueberblick`: 2 bis 6 Sätze. Worum ging es in diesem Jahr, wer waren die wichtigsten Absender, was war das Wichtigste.
- `vertraege`: je Vertrag, Konto, Fahrzeug oder Aktenzeichen eine Aussage: wer, was, welche Nummer, welcher Beitrag.
- `verlauf`: je Vorgang eine Aussage in zeitlicher Reihenfolge (Beitragsrechnung, Bescheid, Kündigung, Mahnung …). Ein Vorgang über mehrere Schreiben ist eine Aussage mit mehreren Quellen.
- `offen`: Fristen, Zahlungen, Antworten, die noch ausstehen könnten. Nur was die Dokumente nahelegen.
- `widersprueche`: Was nicht zusammenpasst, z. B. zwei verschiedene Beiträge für denselben Vertrag, eine Mahnung trotz Zahlung, verschiedene Nummern für denselben Vertrag. Leer, wenn nichts auffällt.

Feste Regeln:

1. Jede Aussage hat in `quellen` mindestens ein Dokument (`D1`, `D2` …), aus dem sie stammt. Aussagen ohne Quelle werden verworfen.
2. Beträge, Daten, Fristen, IBAN, Vertrags-, Kunden-, Versicherungs-, Rechnungs- und Aktenzeichen schreibst du NIE selbst. Du setzt nur den Platzhalter des Werts aus der Werteliste des Dokuments, z. B. `{{D3.W2}}`. Das Programm setzt den genauen Wert ein. Steht ein Wert nicht in der Werteliste, lass ihn weg.
3. Personen und Organisationen schreibst du als Platzhalter aus der Liste der Beteiligten, z. B. `{{A4}}`. Andere Namen nur, wenn sie nicht in der Liste stehen.
4. Nur was in den Dokumenten steht. Keine Vermutungen, keine Ratschläge, keine allgemeinen Erklärungen.
5. Übernimm Aussagen der bisherigen Seite, solange sie stimmen. Formuliere sie nicht ohne Grund um. Ändere nur, was die neuen Dokumente betrifft.
6. Kurz und sachlich, auf Deutsch, ganze Sätze, keine Aufzählungszeichen im Text.
