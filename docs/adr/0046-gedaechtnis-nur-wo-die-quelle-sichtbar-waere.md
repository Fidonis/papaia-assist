---
adr: 0046
title: Gedächtnis nur, wo die Quelle sichtbar wäre
status: Proposed
date: 2026-11-23
tags:
  - daten
  - sicherheit
requirements: [FA-54, FA-50, FA-52, SE-02, AR-05]
supersedes: null
superseded_by: null
---

# 0046. Gedächtnis nur, wo die Quelle sichtbar wäre

## Kontext

Ein Gedächtniseintrag mit dem Etikett `quelle` stammt aus einem nicht
öffentlichen Werkzeugergebnis und trägt nur die Kennungen seiner Quellen
(ADR 0042). Bisher ging ein solcher Eintrag nie in eine Modellanfrage, weil
keine Prüfung der Sichtbarkeit bestand. Die Spezifikation verlangt, dass er
verwendet wird, solange die Person die Quelle lesen darf, und dass er nach
einem Entzug des Leserechts spätestens 60 Sekunden später fehlt und als
„Quelle nicht mehr zugänglich" gesperrt ist (ASS-07, Fassung Ä-18). Die
Server der Plattform bieten dafür die Standardoperation `check_access`:
bis zu 100 Kennungen hinein, erlaubt oder nicht heraus, ohne Inhalt und
ohne Titel (Vertrag V-05 des Kits).

## Entscheidung

1. **Auswahl als reine Funktion.** `app.core.memory_select.effective_entries`
   bekommt die Einträge, die vorher geholten Prüfergebnisse und die Zeit und
   wählt aus: `persoenlich` nur im Direktgespräch, `quelle` nur im
   Direktgespräch und nur, wenn jede Quelle in den letzten 60 Sekunden als
   sichtbar bestätigt wurde, `raum` nur im eigenen Raum, `oeffentlich` immer.
   Gesperrte und gelöschte Einträge nie. Höchstens `ASSIST_MEMORY_PER_STEP`
   Einträge je Schritt (Vorgabe 20, 1 bis 100), die neuesten zuerst.
2. **Prüfung über den Halter.** assist-core fragt für jede Quelle ohne
   frisches Ergebnis assist-gate (`/internal/tools/check`, nur assist-core).
   Der Halter ruft `check_access` des Servers aus dem Plattformkatalog mit
   dem Token der Person für genau diesen Server, Recht `read`. Ein Server,
   dessen Katalogeintrag kein `check_access` mit Wirkung `check` nennt,
   bestätigt nichts. Die Antwort muss genau die gefragten Kennungen in der
   gefragten Reihenfolge mit einem Wahrheitswert beantworten, sonst gilt sie
   als Protokollfehler. Die Prüfung braucht keine Freigabe des Werkzeugs und
   zählt nicht gegen die Tagesgrenze, weil sie nichts liest; ein Notstopp des
   Servers hält sie an.
3. **Zwischenspeicher höchstens 60 Sekunden.** Ergebnisse hält assist-core
   im Prozess, je Server, Art und Kennung, höchstens 60 Sekunden (KE-12).
   Ein Neustart leert ihn; dann wird neu gefragt. Die Spalte
   `source_checked_at` des Datenmodells entfällt dadurch: ein Schreibzugriff
   je Verwendung brächte nichts, was der Speicher im Prozess nicht leistet.
4. **Sperre bei „nicht erlaubt".** Lautet eine Antwort für eine Quelle
   „nicht erlaubt", sperrt assist-core den Eintrag über
   `assist.memory_block(id)` (Migration 0023, nur die Rolle `assist_core`,
   nur für die Person der Transaktion, nur aktive Einträge mit Etikett
   `quelle`). Der Eintrag wird nie wieder verwendet und nicht neu geprüft;
   ein späteres Wiedereinräumen des Rechts hebt die Sperre nicht auf. Je
   Schritt entsteht eine Audit-Zeile `memory_block` (Wirkung `write`, mit
   Korrelationskennung und Anzahl, ohne Inhalt).
5. **Unbestätigt heißt nicht verwendet.** Antwortet der Server nicht, ist er
   gestoppt oder bietet er keine Prüfung, bleibt der Eintrag in diesem
   Schritt draußen, wird aber nicht gesperrt.
6. **Verweis auf die gelesene Ressource.** Nennt der Katalog für eine
   lesende Operation `resource: {type, id_field}`, verweist ein Ergebnis auf
   die Ressource aus dem Argument `id_field`. Ohne diese Angabe bleibt der
   bisherige Verweis auf den Aufruf; er ist nicht prüfbar, der Eintrag wird
   also nicht verwendet.
7. **Anzeige in Mein Bereich.** Die Sammlung `memory_entries` hat das Feld
   `status` (`aktiv` „Wird verwendet", `gesperrt` „Wird nicht mehr
   verwendet, weil Sie die Quelle nicht mehr sehen dürfen."). Ein gesperrter
   Eintrag hat den Zustand `ended` und nur die Aktion Löschen.
8. **Gruppenräume.** Ein Eintrag `quelle` wird im Gruppenraum nicht
   verwendet. Die Prüfung je Mitglied gehört zu den Räumen.

## Folgen

- Einträge aus Quellen wirken jetzt im Direktgespräch, solange die Quelle
  sichtbar ist; ein Entzug wirkt spätestens nach 60 Sekunden.
- Jeder Schritt mit einem solchen Eintrag kostet höchstens einen Aufruf je
  Server und Minute.
- Die Obergrenze je Schritt ordnet nach Anlagezeit, weil die letzte
  Verwendung noch nicht gespeichert wird.

## Nachtrag 2026-12-29: Ein Verweis auf einen Aufruf wird nie gefragt

Punkt 6 nennt den Verweis auf den Aufruf nicht prüfbar. Der Code fragte trotzdem:
Der Server kannte die Kennung nicht, antwortete „nicht erlaubt“, und Punkt 4 sperrte
den Eintrag für immer. Im Lebendtest traf das jeden Satz, der nach einem Werkzeug von
Flow gemerkt wurde.

9. **Kein Aufruf in der Prüfung.** `app.core.memory.is_resource` erkennt den Verweis
   an seiner Form (`<Server>.<Werkzeug>.<Nummer>`, gebildet in `call_id`) und
   entscheidet für jede Stelle, die nach gespeicherten Quellen fragt: Gedächtnis,
   Erinnerungen, Räume. Niemand fragt nach einem Aufruf, und kein eigener Eintrag
   wird deswegen gesperrt. Ein Eintrag mit einem solchen Verweis wird nicht verwendet;
   seine übrigen Quellen werden weiter geprüft und können ihn sperren. Ein Eintrag
   eines Raums mit einem solchen Verweis bleibt, wie bisher, für jedes Mitglied
   verdeckt, weil niemand prüfen kann, wer ihn lesen darf; jedes Mitglied kann ihn
   löschen.
   Eine Erinnerung wird ohne Hinweis dazu zugestellt; vorher stand dort „nicht mehr
   zugänglich“, obwohl sich nichts geändert hatte.
10. **Die Karte sagt es.** Vor und nach dem Speichern steht auf der Karte, dass der
    Eintrag nicht genutzt wird, warum, und dass die Schaltfläche „Merken“ einen Eintrag
    anlegt, der genutzt wird (ADR 0052 Punkt 6). Das Etikett `quelle` bleibt: Die Regel
    aus ADR 0052 Punkt 2 gilt auch für einen Satz, den die Person selbst tippt. Mein
    Bereich unterscheidet die beiden Fälle noch nicht.
11. **Bereits gesperrte Einträge bleiben gesperrt** (Punkt 4). Die Person sieht sie in
    Mein Bereich und kann sie dort oder mit einem Satz im Gespräch löschen. Die Karte
    der Löschung zeigt das Datum, nicht den Text.
