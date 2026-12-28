---
adr: 0072
title: Wissen des Unternehmens in Antworten nur unter Personen der Organisation
status: Proposed
date: 2026-12-24
tags:
  - daten
  - gespraech
  - sicherheit
requirements: [SE-10, SE-14, AR-04, AR-12]
supersedes: null
superseded_by: null
---

# 0072. Wissen des Unternehmens in Antworten nur unter Personen der Organisation

## Kontext

Der Kern hält kurze Einträge des Unternehmens im Gedächtnis der Plattform. Das
Modell-Gateway ergänzt sie in der Anfrage eines Moduls, das mit dem Kopf
`x-papaia-memory: company` darum bittet, bis zur Klasse aus
`x-papaia-data-class` (Fidonis/papaia, `docs/memory.md`). Assistant fragt
Modelle an fünf Stellen: Planer, Leser, „Was habe ich verpasst?“, Sperrliste und
Fähigkeitsprüfung.

## Entscheidung

1. **Nur der Planer.** Er schreibt die Antwort an die Person. Leser und
   Zusammenfassung geben wieder, was im fremden Text steht, und ein Eintrag
   sähe dort wie ein Teil davon aus; Sperrliste und Fähigkeitsprüfung
   beurteilen nur.
2. **Einstellung.** `ASSIST_COMPANY_MEMORY`, `on` oder `off`, Vorgabe `off`.
   Jeder andere Wert verhindert den Start.
3. **Alle, die mitlesen.** Der Code bittet nur dann um die Einträge, wenn in
   dem Raum der Frage und im Raum der Antwort ausschließlich Personen der
   Organisation sind, die Mitgliederliste frisch ist und die Klasse der Anfrage
   nicht über der Obergrenze eines der Räume liegt. Ein Raum ohne Profil zählt
   als Nein. Die Einstellung kann das nicht aufheben.
4. **Nur der Kopf.** Assistant bekommt die Einträge nicht und speichert oder
   protokolliert sie nicht für sich. Was eine Antwort aus ihnen nennt, steht wie
   jede Antwort im Verlauf. Die Klasse der Anfrage ändert sich nicht.

## Folgen

- Das Gateway kennt die Werkzeuge von Assistant nicht. Einen Aufruf, den das
  Modell mit mehr als öffentlichen Einträgen macht, wiederholt es ohne sie; der
  Schritt dauert dann länger.
- Eine Zeit oder ein Betrag aus einem Eintrag steht in keiner gelesenen Quelle;
  die Antwort trägt deshalb den Hinweis, das zu prüfen.
- Ein Gastkonto im Realm gilt als Person der Organisation; das kann Assistant
  nicht unterscheiden. Die Anleitung sagt es.
- Persönliche Einträge und die der Teams sind nicht Teil dieser Entscheidung.
- Assistant kennt heute nur die fragende Person. Ein Raum mit weiteren
  Mitgliedern gilt deshalb als Raum mit Außenstehenden: Die Einträge erreichen
  nur Antworten auf Fragen im Direktraum.

## Verworfene Alternativen

- **Immer an.** Ein Betrieb, der Außenstehende einlädt, gäbe sein Wissen ohne
  Entscheidung weiter.
- **Nur eine Warnung bei Außenstehenden.** Der Code kennt sie und kann ablehnen.
