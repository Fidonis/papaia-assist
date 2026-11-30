---
adr: 0026
title: Plattformweites Sicherheitsprofil, Abrufbremse und Nutzungsübersicht
status: Proposed
date: 2026-11-19
tags:
  - sicherheit
  - kritis
  - verbindungen
requirements: [SE-04, SE-02, DS-04, OP-08]
supersedes: null
superseded_by: null
---

# 0026. Plattformweites Sicherheitsprofil, Abrufbremse und Nutzungsübersicht

## Kontext

Die Produktverantwortung hat am 19.11.2026 entschieden:

- Standardmäßig reicht ein Admin. Das bleibt über die Konfiguration (`.env`)
  einstellbar.
- Das Profil `kritis` soll für die ganze Fidonis AI Plattform gelten, nicht
  nur für das Register.
- Gegen Befund F1 (ein kompromittierter Dienst ruft die Konten aller Personen
  ab, die ihm das erlaubt haben) will sie möglichst viel Sicherheit ohne
  spürbaren Komfortverlust.

## Entscheidung

1. **Plattformweites Profil.**
   - `PAPAIA_SECURITY_PROFILE` (`standard` oder `kritis`) steht in der
     zentralen Konfiguration des Kerns (Kern-ADR 0013, vorgeschlagen).
   - Jedes Modul darf nur strenger sein. `ASSIST_SECURITY_PROFILE` und
     `CONNECT_PROFILE` sind leer und folgen damit der Plattform.
2. **Assist unter `kritis` startet nicht:**
   - ohne Register (also mit dem Entwicklungspostfach aus der Umgebung);
   - mit Register oder Identitätsdienst über `http`;
   - ohne Client-Zertifikat für das Register;
   - mit dem Entwicklungsschalter für Klartext.
3. **Klartext nur mit Schalter.** Zugangsdaten für einen Server ohne TLS
   nimmt Assist nur an, wenn `ASSIST_CONNECT_ALLOW_PLAINTEXT=true`
   gesetzt ist, und das nur in der Entwicklung. Zum Register spricht Assist
   TLS 1.3.
4. **Abrufbremse gegen F1, ohne Komfortverlust.**
   - Ruft ein Dienst innerhalb einer Stunde Zugangsdaten von mehr
     verschiedenen Personen ab als `CONNECT_USE_PERSONS_PER_HOUR` (500),
     wird er angehalten.
   - Das Anhalten steht im Journal und im Protokoll.
   - Andere Dienste laufen weiter.
   - Nur ein Admin gibt den Dienst wieder frei.
   - Im Normalbetrieb merkt niemand etwas.
5. **Nutzungsübersicht.** Jede Person sieht, wann welcher Dienst welches
   ihrer Konten genutzt hat (`GET /api/v1/me/uses`).
6. **Image des Registers:**
   - Basis-Images per Digest festgelegt;
   - SBOM (CycloneDX) im Image, kein pip;
   - OpenSSL 3.5 bietet hybride Post-Quanten-Gruppen zuerst an, unter
     `kritis` nur diese.
7. **Später:** zweckgebundene Freigaben mit Ablaufdatum und
   Token-Austausch nach RFC 8693 für Zugriffe im Gespräch.

## Folgen

- Am lebenden System geprüft (`docs/m6/raw/connections-hardening.txt`):
  - OpenBao 2.4.4: Umhüllen, Bindung an das Konto, Rotation, Neuumhüllung,
    Journalmarken;
  - TLS-Gruppen: `X25519MLKEM768` ausgehandelt; unter `kritis` wird ein
    Client nur mit X25519 abgewiesen.
- Die Abrufbremse zählt je Prozess. Bei mehreren Instanzen gilt die Grenze je
  Instanz. Die Sperre selbst liegt in der Datenbank und gilt für alle.
- Unter `kritis` braucht eine Installation einen Schlüsseldienst und
  Zertifikate, bevor sie startet.

## Verworfene Alternativen

- Ein eigener Schalter je Modul: Ein vergessener Schalter schwächt die
  ganze Installation.
- Jede Nutzung einzeln bestätigen lassen: zu viel Komfortverlust.
- Bremse in der Transaktion des Abrufs: Die Sperre würde mit dem
  abgewiesenen Abruf zurückgerollt.
