---
adr: 0023
title: Härtung des Verbindungsregisters nach dem Sicherheitsgutachten
status: Proposed
date: 2026-11-19
tags:
  - verbindungen
  - sicherheit
  - kritis
requirements: [SE-02, SE-04, DS-04, OP-08]
supersedes: null
superseded_by: null
---

# 0023. Härtung des Verbindungsregisters nach dem Sicherheitsgutachten

## Kontext

Die Produktverantwortung verlangt am 19.11.2026, dass die Fidonis AI Plattform
in kritischer Infrastruktur sicher läuft und auch einem staatlichen Angreifer
standhält. Die offenen Punkte werden mit Fachleuten geklärt. Ein
Sicherheitsgutachten hat Register, Übergabe und beide Clients statisch
geprüft. Ergebnis: Die kryptografischen Bausteine waren in Ordnung. Die
Schwächen lagen im Vertrauensmodell und in der Schlüsselverwahrung (Befunde
F1 bis F18, priorisiert P0 bis P2). ADR 0022 beschreibt einen Stand, den
dieses ADR in den Punkten 2 und 3 ersetzt.

## Entscheidung

1. **Ruhende Zugangsdaten (ersetzt ADR 0022, Punkt 2).**
   - Jedes Konto hat einen eigenen 256-Bit-Datenschlüssel und wird mit
     AES-256-GCM versiegelt.
   - Die zugeordneten Daten binden Konto und Ziel.
   - Der Datenschlüssel ist nach RFC 5649 (Key Wrap with Padding) umhüllt.
   - Fernet entfällt: Es nutzt AES-128 und erfüllt die CNSA-2.0-Vorgaben
     nicht.
2. **Austauschbare Schlüsselquelle.** Die Schnittstelle `KeyProvider` hat
   zwei Umsetzungen:
   - Schlüsseldateien (Modus 0600) für kleine Installationen;
   - die Transit-Engine von OpenBao, angesprochen über HTTP ohne neue
     Abhängigkeit. Der Hauptschlüssel verlässt den Dienst dabei nie.

   Ein HSM über PKCS#11 passt an dieselbe Stelle, ist aber nicht gebaut.
3. **Fail-closed beim Start.** Der Dienst bricht den Start in diesen Fällen
   ab:
   - Gespeicherte Zugangsdaten brauchen einen Schlüssel, der fehlt.
   - Schlüsseldateien sind für andere lesbar.

   Einen ersten Schlüssel legt das Register nur auf einer leeren Datenbank
   an. Einen Schlüssel, den noch Zugangsdaten brauchen, nimmt es nicht außer
   Betrieb.
4. **Übergabe v3 (ersetzt ADR 0022, Punkt 3).**
   - HPKE mit hybridem Post-Quanten-KEM: ML-KEM-1024 mit P-384, dazu
     HKDF-SHA384 und AES-256-GCM.
   - Versiegelt werden Konto, Person, Dienst, die Zufallszahl des Aufrufs,
     das Ziel mit Protokoll, Host, Port, TLS und Pfad sowie eine Gültigkeit
     von 60 s.
   - Assist und Flow nehmen das Ziel nur aus dem versiegelten Teil.
5. **Anmeldung am Register.**
   - Tokens müssen das Register als Zielgruppe tragen.
   - Admin ist nur, wer die Realm-Rolle `connect-admin` hat.
   - Gruppen werden mit vollem Pfad verglichen, Rollen und Gruppen bleiben
     getrennt.
   - Gruppen einer Person kennt das Register selbst. Ein Dienst kann sie
     nicht mehr mitschicken.
   - Fehlende und fremde Konten liefern denselben Code.
6. **Journal.**
   - Jeder Eintrag entsteht in der Transaktion der Änderung, serialisiert.
   - Er deckt seine Zeit ab und trägt eine HMAC-SHA384 unter einem Schlüssel
     außerhalb der Datenbank.
   - Jeder Eintrag geht zusätzlich ins Dienstprotokoll, für einen
     Log-Sammler.
   - Trigger verweigern UPDATE, DELETE und TRUNCATE.
   - `verify-journal` prüft Kette und Marken.
7. **Datenbankrollen.**
   - Der Dienst läuft als `connect_service` mit reinen Datenrechten; das
     Journal darf er nur lesen und ergänzen.
   - Migrationen führt der Eigentümer aus.
   - Der Datenbank-Container läuft ohne Capabilities außer den fünf, die sein
     Einstiegsskript braucht.
8. **Transport und Grenzen.**
   - Am eigenen Port nur TLS 1.3, mit Client-CA als gegenseitiges TLS.
   - Anfragen bis 16 KiB.
   - Geheimnisse: höchstens 8 Felder zu je 4 KiB.
   - Je Dienst ein Token-Bucket auf den Abruf-Endpunkten.
9. **Profil `kritis`.** Mit `CONNECT_PROFILE=kritis` gilt:
   - Vier-Augen-Prinzip ist immer an.
   - Ein Ziel ohne TLS gibt es nicht.
   - Statt Schlüsseldateien ist ein Schlüsseldienst Pflicht.
   - Schlüssel entstehen nicht automatisch.
   - Gegenseitiges TLS ist Pflicht.

   Ohne das Profil bleibt der Standard der Produktverantwortung: Ein Admin
   reicht (ADR 0022, Punkt 1).
10. **Flow.**
    - Der Wert-Cache von 5 s entfällt. Werte gelten nur für eine Einlösung.
    - Hosts werden nach IDNA-Normalisierung exakt verglichen, mit exaktem
      Port.
    - Klartext ist nur mit einem Entwicklungsschalter erlaubt.
    - Zum Register spricht Flow TLS 1.3, auf Wunsch gegenseitig.

## Folgen

- Entwicklungsdaten im Format von ADR 0022 hat Migration 0005 verworfen.
- Am lebenden Register geprüft (`docs/m6/raw/connections-live.txt`, Läufe vom
  19.11.2026):
  - Postfach über Assist und über den Flow-Öffner;
  - TLS 1.3 mit und ohne Client-Zertifikat;
  - `verify-journal`;
  - Datenbankrollen in einem gehärteten Wegwerf-Container.
- OpenBao ist nur gegen einen Nachbau geprüft, nicht am lebenden System.
- Hybrider Post-Quanten-Schlüsselaustausch für TLS braucht OpenSSL 3.5 oder
  neuer im Image. Lokal lief OpenSSL 3.0.16, das ist also nicht geprüft.
- Offen:
  - F1: Ein kompromittierter Dienst kann Konten aller Personen abrufen, die
    ihm das erlauben. Das ist eine Architekturentscheidung, siehe „Braucht
    die Produktverantwortung“.
  - F11: indizierte Abfragen.
  - F13: Vier-Augen-Prinzip als Datenbankregel.
  - F16: Images per Digest, SBOM.
  - PKCS#11.
  - Ausgleichsmaßnahmen für den Ein-Admin-Betrieb: Wartezeit vor der
    Freigabe, Benachrichtigung einer zweiten Person.

## Verworfene Alternativen

- Bei Fernet bleiben: von BSI TR-02102-1 anerkannt, aber nicht CNSA 2.0 und
  ohne zugeordnete Daten.
- Nur X25519 in der Übergabe: Zugangsdaten leben Jahre, mitgeschnittene
  Übergaben wären später mit einem Quantenrechner lesbar.
- Vier-Augen-Prinzip als Standard, wie das Gutachten empfiehlt: Die
  Produktverantwortung hat einen Admin als Standard festgelegt. Für kritische
  Infrastruktur erzwingt das Profil `kritis` das Vier-Augen-Prinzip.
