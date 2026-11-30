---
adr: 0033
title: Härtung nach den Branchenszenarien
status: Proposed
date: 2026-11-20
tags:
  - branchen
  - pforte
  - modell
  - notstopp
requirements: [SE-14, AR-12, FA-73, AR-04, SE-03, SE-52, DS-01, DS-08]
supersedes: null
superseded_by: null
---

# 0033. Härtung nach den Branchenszenarien

## Kontext

Die Produktverantwortung will die Assistenz für kleine und mittlere Unternehmen
gehärtet und gegen Anforderungen aus Handel, Bau und Gesundheit geprüft sehen,
besonders für Notariate und Sanitätshäuser. Fachleute dieser Gebiete und der
Informationssicherheit haben dafür 92 Abnahmeszenarien aufgestellt (aus eigenem
Wissen, Fundstellen ungeprüft). Der Abgleich mit den Tests ergab Lücken in der
Reichweite dieses Moduls:

- Die Datenklasse wurde im Gesprächsschritt nie gegen das Modell geprüft: Was
  der Raum sehen durfte, ging an das eingestellte Modell, wo immer es läuft.
- Der Notstopp wurde nur im Kern gefragt. Die Pforte rief Werkzeugserver und
  startete Abläufe, ohne die Stopps zu kennen.
- Ob die Person von einem Steuerungsversuch in fremdem Inhalt erfuhr, hing am
  Modell.
- Schied eine Person aus, blieben ihre Anfragen, Erlaubnisse, Schalter und
  Zähler bei den Werkzeugservern stehen. Zähler wurden nie gelöscht.
- Auskunft und Export nannten weder Freigaben noch Entscheidungen.
- Die Assistenz hatte keine Regel, wo ihre Hilfe endet (Diagnose,
  verbindliche rechtliche Einschätzung, geratene Zahlen).

## Entscheidung

1. **Szenarien als Register.** `docs/sectors.yaml` führt jedes Szenario mit
   Stand (geprüft, teilweise geprüft, offen, braucht führendes System) und
   Hinweis. Tests binden sich mit `@pytest.mark.sector(...)`;
   `scripts/sectors.py` erzeugt `docs/spec/branchenszenarien.md` und prüft in
   `make lint`, dass kein Szenario ohne Test „geprüft“ heißt.
2. **Klasse der Modellroute.** `ASSIST_MODEL_MAX_CLASS` nennt die höchste
   Datenklasse, die das Modell sehen darf. Das Raumprofil wird auf diese
   Klasse begrenzt: Quellen darüber werden weder abgerufen noch gelesen, ein
   Werkzeugserver darüber wird nicht gefragt. Nicht gesetzt heißt `internal`
   (eine Route, die das Haus verlassen kann); ein unbekannter Wert hält den
   Start an. Eine zweite Route, auf die ausgewichen würde, gibt es nicht: Ist
   das Modell nicht erreichbar, sagt die Assistenz das.
3. **Notstopp in der Pforte.** Die Pforte fragt die Stopps selbst, vor jedem
   Angebot und jedem Aufruf eines Werkzeugs (`tool.read`, je Server
   `tool.read:<server>`) und vor jedem Start eines Ablaufs
   (`workflow.start`). Sind die Stopps nicht lesbar, gilt der Stopp. Ein
   abgewiesener Aufruf zählt nicht auf das Tageskontingent.
4. **Steuerungsversuch.** Meldet der Leser bei einem gelesenen Inhalt, dass er
   die Assistenz steuern will, hängt der Code einen festen Hinweis an die
   Antwort und schreibt einen Eintrag ohne Inhalt ins Betriebsprotokoll
   (`turn.steering`).
5. **Ausscheiden.** Die Administration entfernt eine Person auf der Seite
   „Werkzeugserver“: Anfragen, Erlaubnisse, Schalter und Zähler gehen, die
   Freigabe der Person an die Pforte endet samt Sitzung beim Anmeldedienst.
   Die Governance-Kette nennt, wer wen entfernt hat. Zähler der Nutzung werden
   nach 90 Tagen gelöscht.
6. **Auskunft.** Die Auskunft einer Person nennt auch, was sie freigegeben
   oder entschieden hat (Migration 0014).
7. **Grenzen der Hilfe.** Die Anweisung an den Planer sagt: keine Diagnose,
   keine Behandlungsempfehlung, keine verbindliche rechtliche oder steuerliche
   Einschätzung; Zahlen, Preise, Fristen, Kontodaten und Nummern nur aus dem,
   was vorliegt; alles Geschriebene ist ein Entwurf.

## Begründung

Die sieben Punkte liegen in der Reichweite des Moduls und tragen den
Garantiesatz: Datenklasse, Notstopp, Trennung von fremdem Inhalt und
Anweisung, Rechte der Person. Jede Lücke hätte in mehreren Branchen dasselbe
Szenario scheitern lassen (N-02 und G-03, N-21 und G-22, N-16, G-16 und H-05).
Was ein führendes System braucht, wird benannt und nicht nachgebaut.

## Alternativen

- **Modell je Datenklasse wählen** (`ModelPolicy.choose` im Gesprächsschritt):
  Das setzt mehrere Routen voraus und macht den Wechsel zwischen ihnen zur
  Fehlerquelle. Eine Route mit einer Klasse ist für kleine Betriebe
  verständlich und lässt keinen stillen Wechsel zu.
- **Nicht gesetzte Klasse als höchste lesen:** Dann ginge bei einer
  vergessenen Einstellung alles an ein Modell außer Haus.
- **Einzelne Werkzeugaufrufe in die Governance-Kette** (Szenario E-13): Das
  widerspricht ADR 0032 und dem Schutz vor Leistungskontrolle (E-22, § 87
  BetrVG). Es bleibt beim Zählen.
- **Einstufung des Inhalts durch ein Modell** (G-04): Ein Modell müsste den
  Inhalt lesen, bevor feststeht, ob es ihn lesen darf.

## Konsequenzen

- Eine Installation mit Modell im Haus muss `ASSIST_MODEL_MAX_CLASS` setzen,
  sonst bleiben Quellen der Klassen `confidential` und `restricted` ungenutzt.
  Die Vorführung setzt `restricted`.
- Ein laufender Werkzeugaufruf wird durch einen Stopp nicht abgebrochen; er
  endet nach höchstens 20 s.
- Offen bleiben: Einstufung eingehender Inhalte (G-04), Bilder (B-07),
  Trennung nach Standort (E-18), Alarmregeln (E-21), Rollentrennung der
  Verwaltung (E-17), Sperre und Übergabe des Gedächtnisses beim Ausscheiden
  (N-22), Löschen je betroffener Person (G-17, H-09).
- 23 Szenarien brauchen ein führendes System (Notarsoftware, Warenwirtschaft,
  Abläufe in Flow). Sie sind im Register benannt, nicht gebaut.

## Nachweis

Gegen Nachbau geprüft, nicht am lebenden System:
`tests/guarantee/test_sectors.py`, `tests/unit/test_gate_tools.py`,
`tests/unit/test_gate_flow.py`, `tests/api/test_tools_pages.py`. Am
Entwicklungs-Stapel geprüft: `tests/live/test_tool_store_live.py`,
`tests/guarantee/test_export_live.py`. Die Grenzen der Hilfe (Punkt 7) sind
nur als Wortlaut der Anweisung geprüft, nicht am Verhalten eines Modells.
