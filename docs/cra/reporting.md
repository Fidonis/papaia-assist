# Reporting obligations (CRA Art. 14) and vulnerability handling

Applies to papaia Assist, the channel add-ons and the channel contract test
suite. It follows the process of papaia Flow (Flow specification part 4,
OS-61) so that one team runs one process for the whole Fidonis AI Plattform.

## Roles

| Role | Task | Deputy |
|---|---|---|
| Security contact | receives reports, runs triage, owns the clock | named deputy |
| Product owner papaia Assist | decides on fix and release | managing director |
| Reporting officer | files early warning, notification and final report | security contact |

Names are kept in the internal roster, not in this repository.

## Intake

Reports arrive through the channels in [SECURITY.md](../../SECURITY.md)
(private vulnerability reporting, `security@fidonis.de`). Findings from the
attack collection (SE-50), from customers and from the sister repositories use
the same intake. Each report gets an internal case id and a UTC timestamp:
this is the start of every deadline below.

## Triage (within 2 working days)

1. Reproduce against the latest release candidate.
2. Classify: severity (CVSS 4.0) and whether the vulnerability is
   **actively exploited** or there is a **severe incident** affecting the
   security of the product (Art. 14 (1) and (3)).
3. Check the guarantee set: a finding that breaks one of its parts (rights,
   audience rule, approval levels, separation of foreign content and
   instruction, memory with insight, AI disclosure, governance log, emergency
   stop, backup, offline operation) counts as at least "high".

## Deadlines when Art. 14 applies

| Step | Deadline from awareness | Content |
|---|---|---|
| Early warning | 24 hours | product, whether exploited, member states affected if known |
| Notification | 72 hours | details, mitigation, corrective measures taken or planned |
| Final report (vulnerability) | 14 days after a corrective measure is available | description, severity, impact, attacker information if known, measures |
| Final report (severe incident) | 1 month after the notification | description, root cause, measures |

Channel: the single reporting platform of ENISA, addressed to the CSIRT
designated by the member state (Germany: BSI). The exact way in is to be
confirmed with the BSI (open, see the M6 report).

## Informing users

Operators are told through the release channel and the advisory of the
repository, with the measure they must take (update, switch, emergency stop
`assist` scope). The emergency stop (FA-73) is the first measure for an
exploited vulnerability that touches the gate.

## Corrective measures and record

Fix on the supported line, release with SBOM, advisory, then the final report.
Every step is recorded with time in the case record; the record is kept for
ten years with the technical file.

## Exercise

The process is exercised every year and before 1.0. Records:
[drill-2026-11-17.md](drill-2026-11-17.md).
