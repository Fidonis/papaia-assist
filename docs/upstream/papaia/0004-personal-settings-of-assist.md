# Vorschlag papaia 0004: Erklärung der persönlichen Einstellungen von Assist

**Stand des Ziels:** papaia `717dc5b`. **Patch:** keiner (der Abschnitt
`personal_settings:` und sein Schema entstehen erst im Kern). **Status:** vom Kern
auf dem lokalen Branch `feat/personal-settings` übernommen (b24f31a, 20.11.2026),
nicht zusammengeführt; siehe ADR 0035 Punkt 10 und 12.

Der persönliche Bereich der Fidonis AI Plattform liest je Modul eine Erklärung
(Konzept „Persönlicher Bereich“, Abschnitt 3.1). Kernmodule legen sie als
`personal-settings.yaml` in ihr Modulverzeichnis im Kern. Assist bietet die
Schnittstelle dazu seit ADR 0035 an. Der Kern hat die Erklärung als
`src/ai/assist/personal-settings.yaml` aufgenommen (Ort nach dem Vorbild
`knowledge.yaml`, zum Profil `assist` aus Vorschlag 0001).

Annahmen, die der Kern mit dem Schema festlegt:

- `options` mit Liste und Titeln; die Antwort des Moduls engt sie unter
  `runtime.options.<key>` ein (Teilmenge). Für Stufen und für `group_mode`
  und `attentive_mode` geschieht das immer.
- `boolean` mit `runtime.options` (`[false]`) engt ebenfalls ein; das Konzept
  nennt Laufzeitoptionen nur für Auswahlfelder.
- Werte der Stufen sind Ganzzahlen 0 bis 5 als `choice`, nicht `integer`,
  damit jede Stufe ihren Titel trägt.
- `erasure: request`: Gedächtniseinträge löscht die Person selbst auf der
  Transparenzseite; das Löschen aller Daten geht über die
  Datenschutzbeauftragten.

Die Erklärung selbst steht nicht mehr hier: Es gibt genau eine, im Kern unter
`src/ai/assist/personal-settings.yaml` (Zweig `feat/personal-settings`).

**Seit der Übernahme:** Der Bereich zeigt Assist, sobald der Kern die Datei mit
den Profilen `me` und `assist` rendert; das setzt die Zusammenführung des Branches
voraus.
