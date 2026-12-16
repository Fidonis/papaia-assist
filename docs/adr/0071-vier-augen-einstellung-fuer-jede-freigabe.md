---
adr: 0071
title: Die Vier-Augen-Einstellung der Plattform gilt für jede Freigabe
status: Proposed
date: 2026-12-16
tags:
  - sicherheit
  - governance
requirements: [FA-44, FA-71, SE-05, SE-23, SE-41]
supersedes: null
superseded_by: null
---

# 0071. Die Vier-Augen-Einstellung der Plattform gilt für jede Freigabe

## Kontext

Die Plattform hat eine Einstellung `approvals.four_eyes` im Katalog
(Vorgabe `off`, im Sicherheitsprofil `kritis` immer `on`). Die Prüfung
geteilter Inhalte (SE-23) folgte ihr schon, ausgenommen Inhalte ab der Klasse
vertraulich. Vier andere Freigaben verlangten dagegen fest eine zweite Person:
die Freigabe einer Auftragsversion (FA-71, dazu eine Prüfregel der Tabelle
`assist.mandates`), die Freigabe einer Version des Unternehmensprofils
(FA-44), die Bestätigung einer Rolle für eine Dienstidentität (SE-05) und die
Bestätigung eines Notzugriffs (SE-41). Eine Installation mit nur einer
Administratorin konnte diese Schritte nie abschließen (Fidonis/papaia#808).

## Entscheidung

1. **Ein Schalter.** `approvals.four_eyes` entscheidet für jede Freigabe in
   Assistant, ob die anfragende Person selbst freigeben darf. Assistant hat
   keine eigene Einstellung und keine Ausnahme nach Datenklasse.
2. **`off`** (Vorgabe): Die anfragende Person darf selbst freigeben. Der
   Eintrag der Freigabe trägt `selbstfreigabe`: in der Audit-Zeile der
   Prüfung `detail.selbstfreigabe: true`, in der Governance-Kette der Fakt
   `selbstfreigabe=true` bei `mandate.approved`, `profile.approved`,
   `role.granted` und `breakglass.confirmed`.
3. **`on`** und immer im Profil `kritis`: Eine zweite Person ist nötig; die
   Fehlercodes bleiben (`ASSIST-REVIEW-SELF`, `ASSIST-MANDATE-SELF-APPROVAL`,
   `ASSIST-BREAKGLASS-SECOND`).
4. **Im Zweifel zwei Personen.** Fehlt der Katalog, ist er nicht lesbar oder
   steht etwas anderes als genau `off` darin, gilt `on`. Die Entscheidung
   trifft das Kit (`papaia_kit.catalog.review_decision`), aufgerufen über
   `app.core.four_eyes`, bei jeder Freigabe neu.
5. **Nur die Personenregel ist schaltbar.** Rolle, Begründung, Frist,
   Verantwortung für die Quelle und Protokoll bleiben Pflicht. Ein Notzugriff
   braucht weiter die Rolle `assist-breakglass` zum Auslösen und
   `assist-admin` oder `assist-breakglass` zum Bestätigen.
6. **Datenbank.** Migration 0042 entfernt die Prüfregel
   `approved_by <> author` aus `assist.mandates`; der Rückweg setzt sie mit
   `NOT VALID` wieder, damit selbst freigegebene Versionen bleiben.

Punkt 7 von ADR 0014 gilt mit dieser Personenregel.

## Folgen

- **Positiv**: Eine Installation mit einer Administratorin kann jede
  Freigabe abschließen. Jede Selbstfreigabe ist im Protokoll erkennbar.
- **Negativ**: Mit `off` gibt es auch für vertrauliche Inhalte und den
  Notzugriff keine zweite Person. Wer das braucht, schaltet `on` oder
  betreibt das Profil `kritis`; die Begleitunterlagen nennen das.

## Verworfene Alternativen

- **Ein Schalter je Freigabe**: mehr Einstellungen, und eine Installation
  mit einer Administratorin müsste jede einzeln finden und umlegen.
- **Ausnahme ab Datenklasse vertraulich**: Sie hätte die Prüfung solcher
  Inhalte mit einer Administratorin unmöglich gemacht und eine zweite Regel
  neben dem einen Schalter geschaffen.

## Rangfolge (Heft 7)

Nachvollziehbarkeit (jede Selbstfreigabe im Protokoll) und
Einrichtungsaufwand (ein Schalter). Rechtetreue bleibt: Rollen und Fristen
gelten unabhängig von der Einstellung.

## Verweise

- Fidonis/papaia#808; Kit `papaia_kit.catalog.four_eyes`.
- ADR 0014 (Punkt 7). ADR 0022 und 0023 betreffen das Verbindungsregister des
  Kerns mit eigener Einstellung und bleiben hier unberührt.
- FA-44, FA-71, SE-05, SE-23, SE-41.
