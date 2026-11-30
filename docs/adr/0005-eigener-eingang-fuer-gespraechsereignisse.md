---
adr: 0005
title: Eigener Eingang für Gesprächsereignisse mit den Prüfungen des Flow-Eingangs
status: Proposed
date: 2026-11-17
tags:
  - architektur
  - spike
requirements: [AR-01, AR-02, SE-56, NF-01, NF-02]
supersedes: null
superseded_by: null
---

# 0005. Eigener Eingang für Gesprächsereignisse mit den Prüfungen des Flow-Eingangs

## Kontext

AR-02 lässt Spike S2 entscheiden, ob Gesprächsereignisse über den Eingang von
Flow laufen (Schwelle: zusätzliche Latenz p95 ≤ 300 ms). S2 ließ sich nicht
messen: Es gibt im Kern kein Profil `flow`, und die Flow-Entwicklungsumgebung
schreibt in das Flow-Repo. Vorhandene Teilmessungen aus Flow liegen unter der
Schwelle, decken aber die Strecke bis zum Aktions-Aufruf nicht ab
(`spikes/s2-conversation-inlet/README.md`).

## Entscheidung

Die Rückfallstufe aus Heft 17.1 gilt: `assist-api` hat einen eigenen Eingang für
Gesprächsereignisse mit denselben Prüfungen wie der Flow-Eingang:

- Umschlag nach CloudEvents 1.0 wie im Anbieter-Vertrag v1alpha von Flow, mit
  dem Gesprächsprofil aus AR-01;
- Signatur nach Standard Webhooks (`webhook-id`, `webhook-timestamp`,
  `webhook-signature`), Zeitfenster 300 s, Kennung höchstens einmal je 24 h;
- Entdoppelung über (`source`, `id`);
- kein Endpunkt ohne Prüfung (SE-56).

Alles, was wartet oder auf Dritte wirkt, läuft weiter über Flow (E4). Der
Wechsel auf den Flow-Eingang bleibt ein Austausch des Transports; die Messung
wird nachgeholt, sobald ein Profil `flow` im Kern existiert.

## Folgen

- **Positiv**: Gespräche hängen nicht an einem Modul, das im Kern noch fehlt (R1);
  Latenz liegt in eigener Hand.
- **Negativ**: Zweiter Eingang neben Flow; die Prüfungen müssen gleich bleiben
  (Vertragstests gegen die Flow-Schemas).

## Verworfene Alternativen

- **Flow-Eingang ohne Messung annehmen** — die Schwelle wäre nicht nachgewiesen.
- **Flow-Code unter `spikes/` kopieren und messen** — misst eine Momentaufnahme
  eines Moduls in Entwicklung, nicht den späteren Eingang.

## Rangfolge (Heft 7)

Verlässlichkeit vor Einrichtungsaufwand.

## Verweise

- Spike S2, Flow ADR 0008, 0031, 0034.
