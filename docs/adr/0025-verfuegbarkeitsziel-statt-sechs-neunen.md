---
adr: 0025
title: Messbares Verfügbarkeitsziel statt 99,9999 %
status: Accepted
date: 2026-11-19
tags:
  - betrieb
  - kritis
requirements: [OP-03, OP-04, OP-05, NF-09]
supersedes: null
superseded_by: null
---

# 0025. Messbares Verfügbarkeitsziel statt 99,9999 %

## Kontext

Die Produktverantwortung verlangte am 19.11.2026 eine Lauffähigkeit von
99,9999 %. Das erlaubt 31,5 s Ausfall im Jahr, rund 2,6 s im Monat. Ein
Gutachten zur Betriebssicherheit hat Flow und das Verbindungsregister daran
gemessen. Seine Befunde:

- Gemessene Werte der Repositories verbrauchen das Budget bereits:
  - Leiterwechsel in Flow bis 11,5 s (Spike zu ADR 0005);
  - ein automatischer Datenbank-Failover typisch 10 bis 30 s;
  - Sicherungen halten Schreiber an;
  - Upgrades der Plattform stoppen alles.
- Ein Messintervall von 15 s kann 31 s Budget nicht auflösen. Ein Ziel, das
  sich nicht nachweisen lässt, hilft in einer KRITIS-Prüfung nicht.
- Die eigene Spezifikation von Flow nennt 99,5 % (Klasse S) und 99,9 %
  (Klasse M).

## Entscheidung

1. Assist, Flow und das Register sagen keine 99,9999 % zu.
2. Als Verfügbarkeitsziel wird vorgeschlagen:
   - **Klasse L: 99,95 % im Monat.**
     - Voraussetzungen: mindestens drei Datenbankknoten in drei Fehlerzonen
       mit synchroner Replikation, mindestens zwei Instanzen jedes
       zustandslosen Dienstes, ein geclusterter Identitätsdienst.
     - Gemessen als Anteil der Minuten, in denen externe Sonden erfolgreiche
       Annahmen sehen.
     - Angekündigte Wartung von höchstens 4 h im Quartal ausgenommen.
     - Bestätigte Ereignisse gehen nie verloren (RPO 0).
     - Wiederanlauf nach Verlust eines Knotens oder Standorts in höchstens
       2 min.
   - **Klasse M: 99,9 %**, RTO höchstens 15 min.
3. „Sechs Neunen“ ist nur als Haltbarkeit vertretbar: Kein bestätigter
   Auftrag geht verloren. Das prüfen Chaos-Läufe.
4. Zahlen erscheinen erst nach Messung, also nach Übungen und einer
   60-tägigen Pilotmessung.

## Folgen

- Im Register umgesetzt:
  - Journal transaktional;
  - Migrationen mit Sperre und Prüfsumme;
  - Zeitgrenzen je Sitzung;
  - `/readyz` mit Datenbankprüfung;
  - geordnetes Herunterfahren;
  - fail-closed bei fehlenden Schlüsseln.
- Offen:
  - in Flow: Zeitgrenzen der Engine-Sitzungen, Bereitschaftssignal von
    `flow-control`, Rückstau am Eingang, DSN mit mehreren Hosts;
  - Metriken des Registers;
  - Hochverfügbarkeit der Plattform selbst (Proxy, Identitätsdienst,
    Rolling Upgrades). Das ist Sache des Kerns, nicht dieses Moduls.

## Bestätigung

Die Produktverantwortung hat am 19.11.2026 99,95 % als Untergrenze bestätigt:
weniger wird nicht zugesagt (D27).

## Verworfene Alternativen

- 99,9999 % zusagen: weder erreichbar noch nachweisbar.
