---
adr: 0042
title: Gedächtniseintrag mit Rechteetikett, Zweck und Frist
status: Proposed
date: 2026-11-22
tags:
  - daten
  - sicherheit
requirements: [FA-50, FA-51, FA-54, DS-03, DS-05, AR-10]
supersedes: null
superseded_by: null
---

# 0042. Gedächtniseintrag mit Rechteetikett, Zweck und Frist

## Kontext

Ein Eintrag des Gedächtnisses trug bisher Inhalt, Art, Herkunft und eine
Sichtbarkeit `person:<id>` oder `room:<id>`. Es fehlten das Rechteetikett,
der Zweck, der Zeitpunkt der Anlage und ein Ablauf für jeden Eintrag. Ein
Eintrag, den die Person sich merken lässt, nachdem ihr eine Quelle gezeigt
wurde, galt als persönlich, obwohl die früheren Zeilen des Gesprächs mit dem
Inhalt der Quelle an das Modell gehen. Eine Frist für das Gedächtnis gab es
nicht, ebenso wenig einen Umgang mit Konten, die deaktiviert werden. Die
Spezifikation verlangt beides (ASS-06, ASS-11, Wortlaut ISB-B06, ISB-B07).

## Entscheidung

1. **Etikett vom Code.** `label_for` bestimmt das Etikett aus dem Kontext
   des Schritts: Hat ein Schritt dieses Gesprächs innerhalb der mitgesendeten
   früheren Zeilen ein nicht öffentliches Ergebnis gezeigt, wird der Eintrag
   `quelle` mit den Kennungen dieser Ergebnisse (`catalog_id`,
   `resource_type`, `resource_id`) und der höchsten Datenklasse darunter.
   Sonst wird er im Gruppenraum `raum` mit dem Raum, im Direktgespräch
   `persoenlich`. `oeffentlich` setzt der Code nie. `learn` nimmt kein
   Etikett entgegen; eine Angabe des Modells hat keine Wirkung.
2. **Quellenmarken.** Nach jedem Schritt der Person hält `assist-core` die
   Kennungen der gezeigten Ergebnisse in `assist.memory_source_marks` fest
   (nur Kennungen, Zeilenregel je Person, die letzten 50 Schritte je Raum).
   Beim Merken zählen so viele Schritte, wie Zeilen an das Modell gehen
   (`ASSIST_HISTORY_MAX_LINES`), mindestens aber die letzten zehn Schritte des
   Raums. Das Fenster hängt nicht am Verlauf für das Modell: Ohne Verlauf
   (Matrix, Zulip, Talk) oder mit 0 Zeilen hat die Person die Quelle trotzdem
   gesehen (Löschen des Gesprächs: Nachtrag 2026-12-29). Jeder Schritt hat
   mindestens eine Zeile, die Zählung ist also eher zu weit als zu eng. Die Marken überstehen einen Neustart.
3. **Verwendung.** Persönliche Einträge nur im Direktgespräch, Raumeinträge
   nur in ihrem Raum. Einträge mit `quelle` werden nicht verwendet, bis die
   Sichtbarkeitsprüfung der Quellen für alle Anwesenden besteht; bis dahin
   fehlen sie in jeder Modellanfrage, bleiben aber für die Person einsehbar.
4. **Zweck.** Feste Liste: `personal_assistance` (Unterstützung der Person im
   Gespräch) und `room_collaboration` (Zusammenarbeit im Raum). Der Code wählt
   den Zweck nach der Herkunft.
5. **Frist.** Jeder Eintrag erhält bei der Anlage seinen Ablauf:
   `ASSIST_MEMORY_MAX_DAYS` Tage nach der Anlage, 1 bis 1095 (36 Monate),
   Vorgabe 1095. Ein später verkürzter Wert gilt auch für ältere Einträge,
   weil der Lauf das Frühere von beiden nimmt; der Kern prüft dieselbe Grenze
   schon beim Lesen, also auch vor dem nächsten Lauf. Der Lauf löscht fällige
   Einträge endgültig aus der Tabelle; das Löschprotokoll nennt Kennung,
   Eigner und Grund `expiry`, nie den Inhalt.
6. **Lauf ohne eigenen Zeitgeber.** `assist-core` führt den Lauf beim Start
   und bei jedem signierten Ereignis `papaia.assist.retention.tick.v1` am
   Eingang aus. Den Takt gibt der eine Fälligkeitsdienst vor (ADR 0041, löst
   FA-61 ab); der Kern hat keine Schleife mit Warten. Ein fehlgeschlagener Lauf wird ohne
   Inhalt protokolliert, der nächste versucht es wieder.
7. **Gedächtnis aus.** Bei `learning_mode = off` entsteht kein Eintrag; die
   Person erhält den festen Satz aus F-ASS-11. Bestehende Einträge gehen in
   keine Modellanfrage und bleiben einsehbar.
8. **Ausscheiden.** Ein deaktiviertes Konto steht in `assist.person_leavers`.
   Eingetragen wird es mit der Eigentümerrolle (`assist.person_deactivate`);
   kein Dienst hat dieses Recht. Der Betrieb hält dabei die Kanalkennung der
   Person und die Kennung ihres Assistenten fest; `assist.person_erase` nimmt
   diese Werte aus dem Vermerk, nie vom Aufrufer, denn `assist-core` setzt die
   Person frei. Ab dann beantwortet `assist-core` für die
   Person nichts mehr und verwendet nichts von ihr. Nach
   `ASSIST_LEAVER_DELETE_DAYS` Tagen (0 bis 90, Vorgabe 30) löscht
   `assist.person_erase` alle Daten der Person:
   - Gedächtnis: Einträge (mit Löschprotokoll, Grund `leaver`) und
     Quellenmarken;
   - Gespräch: Zeilen, Wartemarke, Hinweise von Flow (`flow_notices`);
   - Einstellungen;
   - Fälle mit ihren Wiedervorlagen (`cases`, die Erinnerungen), über die
     Kanalkennung der Person;
   - versiegelte Zugänge, Vollmachten und Widerrufe (`sealed_grants`,
     `delegations`, `grant_revocations`);
   - Werkzeuge: Anfragen, Abschaltungen, Nutzung (`tool_persons`,
     `tool_off`, `tool_usage`);
   - Zustand des eigenen Kerns: Entwürfe von Workflow-Starts und
     Stummschaltungen (`workflow_drafts`, `room_mutes`), über die Kennung des
     Assistenten.

   Danach legt sie einen Löschnachweis an: Digest der Person, Zeit, Anzahl je
   Tabelle (auch null), kein Inhalt. `erased_at` hält die Löschung fest; ein
   späterer Lauf löscht nicht erneut und schreibt keinen zweiten Nachweis.
   Die Frist prüft auch die Datenbank: Die übergebene Uhr gilt höchstens bis
   zu ihrem eigenen `now()`, die übergebene Frist muss zwischen 0 und 90
   Tagen liegen. Ebenso nimmt `assist.memory_expire` keine Uhr an, die der
   Datenbank vorausgeht; ein Dienst kann so nichts vorzeitig löschen.

   Ein Repo-Test findet jede Tabelle mit einer Spalte `person`, `owner`,
   `principal` oder `assistant` aus den Migrationen und verlangt, dass die
   Funktion sie leert oder dass sie hier mit Grund ausgenommen ist:
   - `memory_deletions`: Kennung, Eigner und Grund gelöschter Einträge, ohne
     Inhalt; wird nach einer Wiederherstellung erneut angewendet (FA-52),
     damit ein gelöschter Eintrag nicht zurückkommt.
   - `person_leavers`: der Vermerk der Deaktivierung und der Löschung; er
     verhindert Verwendung und doppelte Löschung.

   Tabellen ohne Spalte der Person bleiben außen vor, jede mit Grund im Test:
   `governance` (unveränderliche Hash-Kette nach SE-52 ohne Inhalt; eine
   gelöschte Zeile bräche den Nachweis jeder späteren), `inbox` (ohne
   Schlüssel der Person; ein Ereignis ist nach der Verarbeitung leer, und
   Ereignisse einer ausgeschiedenen Person werden ohne Antwort verarbeitet),
   `erasure_proofs` sowie Mandate, Stopps und Freigaben der Organisation.

   Der Digest im Nachweis ist ein ungesalzener SHA-256 der Personenkennung.
   Er ist absichtlich verknüpfbar: Der Betrieb kennt die Kennungen und weist
   die Löschung je Person nach. Er ist nicht anonym. Kein Dienst hat ein
   Recht an `erasure_proofs`.
9. **Prüfprotokoll.** Jeder Lauf, der löscht, schreibt eine Zeile
   `papaia.audit/1` mit Dienstidentität `assist-core`, Wirkung `delete`, den
   Tabellen und der Anzahl, ohne Inhalt.
10. **Bestand.** Migration 0019 setzt alte Einträge auf `persoenlich` (oder
    `raum` bei `room:`), Anlage gleich Herkunft und Ablauf höchstens 36 Monate
    nach der Herkunft. `assist-migrate` schlüsselt Eigner, die noch eine
    Kanalkennung tragen, mit `ASSIST_MEMBER_PERSONS` auf die Personenkennung
    der Plattform um, in den Einträgen und im Löschprotokoll, damit eine
    Wiederherstellung weiter greift. Eine Umschlüsselung, die Zeilen ändert,
    steht mit den Anzahlen (ohne Kennungen) in der Governance-Kette
    (`memory.rekey`). Quellenmarken, Gespräch und Einstellungen tragen seit
    ihrer Anlage die Personenkennung und brauchen keinen Schritt.
11. **Erinnerungen.** Die Löschung eines Ausscheidens erfasst auch die
    Erinnerungen der Person (`reminders`), ihre Zustellungen
    (`reminder_deliveries`) und ihre Aufträge an den Fälligkeitsdienst
    (`timer_jobs`), je mit eigener Anzahl im Nachweis.

## Folgen

- Die Spalte `visibility` entfällt; Etikett, Raum, Quellen, Klasse, Zweck,
  Anlage und Zustand sind Spalten mit geschlossenen Mengen und Prüfregeln.
- Die Bestätigung nach zwölf Monaten ohne Nutzung (E-19) braucht den Hinweis
  an die Person und `last_used_at`; sie kommt mit der Verwaltung der Einträge.
- `assist-api` stellt Erinnerungen eines deaktivierten Kontos bis zur
  Löschung noch zu; die Sperre dort kommt mit einem Folgeticket.
- Das Signal der Plattform zum Ausscheiden ist noch nicht angebunden; bis
  dahin trägt der Betrieb ein deaktiviertes Konto mit der Eigentümerrolle ein.
- Der Takt aus dem Fälligkeitsdienst `assist-timer` (ADR 0041, Auftragsart
  `retention`) ist noch nicht angebunden. Der Lauf erreicht außerdem nur
  Personen, deren Laufzeit `assist-core` gerade im Speicher hält, nach einem Start
  also niemanden. Bis beides steht, wird die Löschfrist eines Ausscheidens
  (ASS-11-A3) nicht von selbst eingehalten, und abgelaufene Einträge bleiben
  ungenutzt in der Tabelle. Der Betrieb löscht von Hand (`deploy/papaia-addon/README.md`,
  „Erase a person who left“), und Mein Bereich nennt keine Frist. Die Anbindung ist
  ein eigenes Folgeticket.

## Verworfene Alternativen

- Etikett aus der Modellausgabe übernehmen: Das Modell könnte einen Eintrag
  aus einer Quelle als persönlich ausgeben.
- Quellen nur im Prozess merken: Nach einem Neustart gingen die früheren
  Zeilen mit dem Inhalt der Quelle weiter an das Modell, der Eintrag wäre aber
  persönlich.
- Eigene Schleife mit Warten im Kern: widerspricht ADR 0041 (ein
  Fälligkeitsdienst, kein weiterer Zeitgeber).

## Nachtrag 2026-12-28: Personen, die in einem Wert stehen

Auskunft (DS-08) und Löschung suchten nach Spalten, die eine Person benennen.
An vier Stellen steht die Person in einem Wert:

- `stops.value`: der Nothalt für eine Person, auch wenn ihn die Verwaltung
  gesetzt hat,
- `governance`: bei `stop.set` und `stop.lifted` dieses Nothalts steht die
  Kennung in `detail`, bei `tool.granted` und `tool.revoked` am Ende von
  `object` (`server/tool:<Person>`),
- `workflow_drafts.room` und `room_mutes.room`: der Raum des Direktgesprächs
  heißt `web:<Person>`.

Migration 0043 ändert beide Funktionen. Der Export liefert diese Zeilen. Die
Löschung eines Ausscheidens entfernt den Nothalt der Person, mit eigener Anzahl
`stops` im Nachweis, und die Entwürfe und Stummschaltungen ihres
Direktgesprächs.
Zu Punkt 8: Von den Nothalten bleiben nur die der Organisation, auch die, die
die ausscheidende Person selbst gesetzt hat. Die Governance-Kette bleibt
unverändert (SE-52).

Nicht geändert: Der Publikumsstempel einer Antwort an eine andere Person
(`room_messages.audience`, `room_asks.members`) nennt die Kennung bis zum Ende
der Aufbewahrung der Raumzeilen; der Export eines Mitglieds bleibt nach ADR 0054
Punkt 5 bei den eigenen Zeilen. Prüfsummen über die Kennung (`channel_tests`,
`usage_seen`, `web_sessions`) gibt der Export nicht aus.

## Nachtrag 2026-12-28: Entwürfe und Stummschaltungen gehen nach dem Raum

Punkt 8 ließ `workflow_drafts` und `room_mutes` über die Kennung des
Assistenten löschen. Seit ADR 0060 bedient ein Kern alle Personen mit einem
Assistenten, die Zeilen aller tragen also dieselbe Kennung: Die Löschung eines
Ausscheidens entfernte die Entwürfe und Stummschaltungen aller, und
Gruppenräume waren danach nicht mehr stumm. Seit Migration 0044 entscheidet der
Raum:

- Entwürfe: nur die des Direktgesprächs (`web:<Person>`). Ein Start eines
  Workflows wird nur dort vorgemerkt (ADR 0029 Punkt 7), ein Gruppenraum hat
  keine Entwürfe.
- Stummschaltungen: die des Direktgesprächs. Die eines Gruppenraums gehört dem
  Raum: Jede Person darin darf sie setzen, sie wirkt für alle (ADR 0017 Punkt 5)
  und nennt niemanden. Sie bleibt, auch wenn die ausscheidende Person sie
  gesetzt hat.
- Geht ein Gruppenraum mit der Löschung, weil niemand mehr darin ist, geht seine
  Stummschaltung mit.

Die Kennung des Assistenten steht weiter im Vermerk (`person_deactivate` bleibt
unverändert), wählt aber keine Zeilen mehr aus. Direktgespräche gibt es in
dieser Version nur im Gesprächsfenster (ADR 0060). Eine Kanalbrücke mit eigenen
Direkträumen muss ihre Räume der Auskunft und der Löschung nennen.

## Nachtrag 2026-12-29: Marken gehen mit dem Gespräch

„Gespräch löschen“ löschte die Zeilen, nicht die Quellenmarken: Ein danach
gemerkter Satz trug weiter die Quellen der gelöschten Schritte.

10. **Marken des Gesprächs.** `assist-api` löscht mit den Zeilen auch die
    Quellenmarken des Direktgesprächs (Migration 0048: `DELETE` und `SELECT` nur
    auf `person` und `room`; die Verweise liest `assist-api` nicht). Das ändert
    Punkt 2: Dort zählt, was die Person gesehen hat, auch wenn das Modell es nicht
    mehr bekommt. Nach dem Löschen steht der Text weder dem Modell noch der Person
    vor Augen. Schreibt sie danach etwas auf, was sie gelesen hat, ist es wie ein
    Eintrag über die Schaltfläche „Merken“ ihre eigene Angabe und nur in ihrem
    Direktgespräch wirksam (ADR 0052 Punkt 6).
11. **Offene Karte.** Eine Karte behält die Quellen, mit denen sie vorgeschlagen
    wurde. „Speichern“ und „Ändern“ rechnen sie mit denen der letzten Schritte
    zusammen; das Löschen des Gesprächs dazwischen ändert das Etikett nicht.
