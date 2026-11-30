# Vorschlag papaia-flow 0001: Rolle für Module an der Governance-Kette

**Stand des Ziels:** papaia-flow `fe5c678`. **Patch:** `0001-governance-role-for-modules.patch`
(mit `git apply --check` geprüft, nicht angewandt, nicht getestet).
**Schalter im Assistenten:** `ASSIST_GOVERNANCE_FLOW` (aus). **Status:** nicht angenommen.

## Anlass

SE-52 verlangt, dass Aufträge, Vollmachten, Verknüpfungen, Stufen, Rollen und
Not-Aus in der Governance-Kette von Flow stehen. Flow schreibt Einträge nur über
die SQL-Funktion `flow_gov.append`; eine Schnittstelle für Module gibt es nicht.

## Vorschlag

Eine Hilfsfunktion `module_governance_role(module)` erzeugt eine Anmelderolle
`<modul>_gov`, die nur `flow_gov.append` ausführen darf (über das vorhandene
`governance_grants`). `flow-control` legt die Rolle bei der Installation eines
Moduls an und setzt das Passwort aus dem Geheimnisspeicher. Prüfung von Aktion und
Detail bleibt in Flow.

## Bis zur Annahme

Der Assistent führt eine eigene Kette gleicher Form (ADR 0009) und spielt sie bei
Annahme in die Flow-Kette ein (Einträge mit Ursprungs-Hash im Detail).
