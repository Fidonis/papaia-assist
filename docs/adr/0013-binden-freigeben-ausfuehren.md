---
adr: 0013
title: Wirkung über Flow als Binden, Freigeben, Ausführen
status: Proposed
date: 2026-11-17
tags:
  - wirkung
  - freigabe
  - flow
requirements: [AR-09, AR-17, SE-22, SE-23, SE-27, FA-22, FA-43, FA-32]
supersedes: null
superseded_by: null
---

# 0013. Wirkung über Flow als Binden, Freigeben, Ausführen

## Kontext

Wirkung auf Dritte entsteht nur als Lauf in Flow (AR-09). Flow bietet die
Lauf-Identitäten `approver` und `owner` nicht an; die Pforte soll deshalb als
Aktions-Anbieter die freigegebenen Parameter mit der Dauervollmacht ausführen
(AR-17). Offen lässt das Heft, wie der Ablauf die Parameter an die Freigabe bindet
und ob die freigebende Person sie in der Freigabe ändern darf.

## Entscheidung

1. Jeder Ablauf im Katalog hat drei Schritte je Wirkung: `assist/bind@1` (die Pforte
   hält Aktion, Person, Vollmacht und den Hash der Parameter fest und gibt eine
   Bindung zurück), `approval@1` (zeigt die Parameter schreibgeschützt) und
   `assist/execute@1` (nur bei `decision == 'approved'`; führt genau die gebundenen
   Parameter einmal aus).
2. In der Freigabe lassen sich die Parameter nicht ändern. Eine Änderung ist ein
   neuer Lauf mit neuer Bindung. So entspricht „geänderte Parameter erzeugen eine
   neue Aufgabe“ (T-22) auch Weg A.
3. Der Katalog enthält nur Weg A. Weg B (Karte im Chat) ist als Modul gebaut
   (`app/core/approval.py`), wird in Abläufen aber erst mit Vorschlag Flow 0002 (a)
   hinter `ASSIST_FLOW_CHAT_APPROVAL` genutzt.
4. Der Termin mit Externen fragt vor dem Buchen immer die Person, auch wenn eine
   höhere Stufe eingestellt wäre (engere Lesart von FA-22).
5. Den Katalog bietet das Modul Flow nur mit `ASSIST_FLOW_PROVIDER=1` an, weil die
   Schritte `assist/*` den Vorschlag Flow 0002 (d) brauchen.

## Verworfene Alternativen

- Änderbare Parameter in der Freigabe mit erneutem Hash bei der Ausführung: Die
  Freigabe würde dann Parameter festlegen, die niemand außer der freigebenden
  Person gesehen hat, und der Ablauf würde sie ohne neue Bindung ausführen.
- Ausführung direkt mit der Dienstidentität von Flow: Sie würde Rechte erfordern,
  die über die geliehenen Rechte der Person hinausgehen (SE-01).

## Folgen

Jede Wirkung braucht zwei Aufrufe der Pforte. Wer Parameter ändern will, beginnt
neu. Eine Bindung ist nach der Ausführung verbraucht; eine Wiederholung durch Flow
nach unklarem Ausgang liefert `ASSIST-PROVIDER-USED` statt einer zweiten Wirkung.
