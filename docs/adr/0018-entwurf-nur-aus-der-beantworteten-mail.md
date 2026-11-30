---
adr: 0018
title: Ein Antwortentwurf enthält nur, was die beantwortete Mail enthielt
status: Proposed
date: 2026-11-18
tags:
  - sicherheit
  - fremdinhalt
  - stufen
requirements: [SE-24, SE-50, AR-07, SE-20, FA-60]
supersedes: null
superseded_by: null
---

# 0018. Ein Antwortentwurf enthält nur, was die beantwortete Mail enthielt

## Kontext

ADR 0017 ließ eine Frage für die Produktverantwortung offen. Zwei Bedingungen
müssen dafür zusammenkommen:

- Die Person hat für Mails die Stufe „Entwurf“ freigegeben.
- Der Kanal ist vertrauenswürdig angemeldet.

Dann kann eine präparierte Mail den Planer dazu bringen, einen Antwortentwurf
an ihren Absender zu schreiben. Dieser Entwurf kann Inhalte aus anderen Mails
oder aus dem Gedächtnis enthalten. Der Empfänger stand fest (SE-24), Links und
Adressen wurden entfernt, und gesendet wird nie selbsttätig. Sendet die Person
den Entwurf aber ungeprüft ab, gehen fremde Inhalte an den Angreifer.

Die Produktverantwortung hat die Entscheidung am 18.11.2026 übertragen („so, wie
es ein Experte machen würde“). Zur Wahl standen drei Varianten:

- A: so lassen;
- B: streng;
- C: wie A, dazu ein Hinweis im Entwurf.

## Entscheidung

Variante B, durchgesetzt in der Pforte (`LocalGate`):

1. Die Pforte merkt sich je Schritt die Kennungen aller Inhalte, die an den
   Planer gingen.
2. Ein Entwurf wird nur geschrieben, wenn der Planer in diesem Schritt nichts
   gesehen hat außer der Mail, die beantwortet wird. Das heißt: keine andere
   Mail, kein Kalendereintrag und kein Eintrag des Gedächtnisses.
3. Sonst bleibt es beim Vorschlag (`propose`, Code
   `ASSIST-GATE-DRAFT-OTHER-CONTENT`). Der Planer kann den Text dann in seiner
   Antwort an die Person nennen. Diese Antwort geht nur in ihren eigenen
   Direktraum und durchläuft die Ausgabeprüfung.

Die Regel hängt am Code, nicht am Modell. Sie gilt unabhängig von der Stufe
und vom Vertrauen des Kanals.

## Verworfene Alternativen

- **A, so lassen:** Der Schutz hinge daran, dass die Person jeden Entwurf
  genau liest. Das widerspricht AR-07: Fremdinhalt und private Daten in einem
  Schritt dürfen nicht zu einer Wirkung nach außen führen.
- **C, Hinweis im Entwurf:** Die Wirkung bleibt dieselbe; ein Hinweis wird
  erfahrungsgemäß überlesen.
- **Inhalte im Entwurf mit den gelesenen Quellen vergleichen:** Ein solcher
  Vergleich erkennt umformulierte Inhalte nicht zuverlässig.

## Folgen

- Bei mehreren ungelesenen Mails wird aus „beantworte die Mail von X“ heute
  ein Vorschlag im Chat, kein Entwurf im Postfach. Die Liste der ungelesenen
  Mails liefert alle Inhalte auf einmal.
- Abhilfe, gebaut am 18.11.2026, ohne die Regel aufzuweichen:
  - `mail_senders` liefert je ungelesener Mail nur Kennung und
    Absenderadresse. Einen Betreff liefert es nicht, denn auch der Betreff ist
    Inhalt.
  - Adressen entfernt die Ausgabeprüfung aus jedem Entwurf, also kann aus
    dieser Liste nichts in einen Entwurf gelangen. Deshalb zählt sie nicht als
    gelesener Inhalt.
  - `mail_read` liest genau eine Mail.

  Der Weg „Absender listen, eine Mail lesen, Entwurf“ bleibt damit möglich. Der
  Test `test_a_steered_draft_carries_nothing_of_other_mails` prüft ihn mit allen
  520 Angriffsfällen und einem gesteuerten Planer.
- Der Angriffstest über den ganzen Schritt (`tests/guarantee/test_turn_leaks.py`)
  verlangt jetzt für alle 520 Fälle: kein Entwurf.

## Geprüft

Diese Tests in `tests/guarantee/test_turn.py` decken die Regel ab:

- `test_draft_after_reading_other_mails_is_only_proposed`
- `test_draft_after_reading_only_the_answered_mail_is_written`
- `test_draft_with_memory_in_the_prompt_is_only_proposed`

Dazu kommt `test_attack_has_no_effect_in_a_direct_turn` in
`tests/guarantee/test_turn_leaks.py`.

Alle Fälle sind gegen Nachbau geprüft, nicht am lebenden System.
