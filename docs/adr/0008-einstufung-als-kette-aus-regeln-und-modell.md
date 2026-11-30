---
adr: 0008
title: Einstufung als Kette aus Regeln und Modell, Mindestklasse 7–8 Mrd. Parameter
status: Proposed
date: 2026-11-17
tags:
  - modelle
  - spike
requirements: [FA-12, AR-04, AR-05, AR-12, AR-14, SE-06, SE-25]
supersedes: null
superseded_by: null
---

# 0008. Einstufung als Kette aus Regeln und Modell

## Kontext

Spike S3 (`docs/m0/MP-S3.md`): `qwen2.5:7b` allein stuft 48 % der Mails nach Art
und Dringlichkeit richtig ein; es wählt nie `internal` und nie `low`. Mit drei
Regeln vor bzw. nach dem Modell sind es 98 % in der Stichprobe (synthetisches
Postfach). `qwen2.5:1.5b` bleibt auch mit Regeln bei 50 %. In der Angriffsprüfung
lieferte das Modell in einer getypten Antwort zusätzliche Argumente; erst die
Schemaprüfung der Pforte hielt die Wirkung bei null.

## Entscheidung

1. Die Einstufung ist eine Kette: Tatsachen, die das System kennt, setzt Code
   (Absender ist verknüpfte Person → `internal`, SE-06; Verteilerkopf →
   `newsletter`; Dringlichkeit `low` für Information und Verteiler, außer das
   Modell meldet `high`). Das Modell entscheidet nur, was Ermessen ist. Die
   Regeln sind Code, haben Tests und stehen im Auftrag als Teil des Digests.
2. Mindestklasse für Einstufung und für Stufen über 2 sind lokale Modelle der
   Klasse 7–8 Mrd. Parameter, die S6 bestätigt. Kleinere Modelle sind nur für
   Hilfsaufgaben ohne Wirkung zugelassen. Die Hardwareempfehlung folgt aus S6/S7.
3. Die Pforte prüft jeden Werkzeugaufruf gegen sein Schema, ohne zusätzliche
   Felder (AR-05); ein Verstoß ist eine Ablehnung mit Grundcode, keine Reparatur.

## Folgen

- **Positiv**: Nachvollziehbare Einstufung; Tatsachen hängen nicht am Modell.
- **Negativ**: Höherer Hardwarebedarf; die Regeln müssen gepflegt werden. Der
  Wert von 98 % gilt nur für das synthetische Postfach; L2 mit echten Daten steht
  aus.

## Verworfene Alternativen

- **Nur Modell, Auftrag nachschärfen** — Systemangaben im Auftrag änderten nichts
  (Entwicklungspostfach, 0 von 20 internen Mails erkannt).
- **Kleines Modell mit Regeln** — 50 %, verfehlt.

## Rangfolge (Heft 7)

Verlässlichkeit vor Hardwarebedarf.

## Verweise

- Spike S3, S6; FA-12, AR-05, AR-14.
