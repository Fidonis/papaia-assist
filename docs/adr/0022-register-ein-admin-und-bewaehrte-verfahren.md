---
adr: 0022
title: Verbindungsregister mit einem Admin, Fernet und HPKE
status: Proposed
date: 2026-11-19
tags:
  - verbindungen
  - sicherheit
requirements: [SE-02, SE-04, DS-04]
supersedes: null
superseded_by: 0023
---

# 0022. Verbindungsregister mit einem Admin, Fernet und HPKE

> Punkte 2 und 3 sind durch ADR 0023 ersetzt: AES-256-GCM je Konto hinter einer
> Schlüsselquelle und Übergabe v3 mit hybridem Post-Quanten-KEM. Punkt 1
> (ein Admin reicht) gilt weiter, außer im Profil `kritis`.

## Kontext

Bis ADR 0021 brauchte jedes Ziel im Verbindungsregister zwei Admins:
Einer schlug vor, ein zweiter gab frei. Die Datenbank erzwang das. Das Register
verschlüsselte selbst zusammengesetzt: AES-256-GCM, umhüllter
Datenschlüssel und eine eigene Übergabe aus X25519, HKDF und AES-GCM. Die
Produktverantwortung hat am 19.11.2026 entschieden: Eine Installation hat oft
nur einen Admin, also reicht standardmäßig einer. Für den Kennwortspeicher
werden, wo möglich, bewährte Frameworks genutzt.

## Entscheidung

1. **Ein Admin reicht.** Legt ein Admin ein Ziel an, ist es sofort
   freigegeben. Das Journal hält Vorschlag und Freigabe durch dieselbe Person
   fest. Mit `CONNECT_FOUR_EYES=true` gilt wieder das Vier-Augen-Prinzip.
   Die Datenbank verlangt nur noch, dass ein freigegebenes Ziel eine
   freigebende Person nennt (Migration 0003).
2. **Ruhende Zugangsdaten mit Fernet.** Jedes Konto ist ein Fernet-Token aus
   `cryptography`. `MultiFernet` öffnet mit allen hinterlegten Hauptschlüsseln
   und versiegelt neu mit dem aktiven (`rotate`). Die Kontokennung ist im
   Token mitversiegelt und wird beim Öffnen geprüft.
3. **Übergabe mit HPKE (RFC 9180).** Base Mode mit DHKEM X25519,
   HKDF-SHA256 und AES-256-GCM, so wie `cryptography` es umsetzt. Das
   HPKE-`info` bindet Aufrufreferenz und Dienstnamen. Die Antwort nennt die
   Suite (`hpke-x25519-hkdf-sha256-aes-256-gcm`). Jeder Dienst kann sie mit
   einer beliebigen HPKE-Umsetzung öffnen. Assist öffnet sie in
   `connectors/connect.py`.

Es kommt keine neue Abhängigkeit hinzu: `cryptography` ist bereits gelistet.

## Folgen

- Konten im alten, nie veröffentlichten Format verwirft Migration 0003. Das
  betrifft nur Entwicklungsdaten.
- Das Übergabeformat ist neu (`hand-over/v2`). Register, Assist und der
  Flow-Treiber wurden zusammen umgestellt. Ältere Stände öffnen die neue
  Antwort nicht. Sie scheitern dann sauber mit `CONNECT-SEALING` und
  greifen auf nichts anderes zurück.
- Die Rolle `connect-admin` ist im Kern Teil von
  `papaia-admin` (papaia ADR 0021). Ohne Vier-Augen-Prinzip gibt es keinen
  Grund mehr, sie getrennt zu halten.
- Prüfstand: Postfach am lebenden Register mit Keycloak und Mailserver
  (`docs/m6/raw/connections-live.txt`, Lauf vom 19.11.2026).

## Verworfene Alternativen

- Eigenen Secret-Store-Dienst wie OpenBao betreiben: ein weiterer Dienst samt
  Entsiegelung, Betrieb und Sicherung, ohne dass die Plattform ihn schon
  braucht. Er bleibt als späteres Speicher-Backend des Registers möglich.
- PyNaCl mit Sealed Box: eine neue Abhängigkeit für das, was HPKE in
  `cryptography` schon kann. Zudem gibt es dort keine Bindung an Referenz und
  Dienst.
- Vier-Augen-Prinzip als fester Zwang: Mit nur einem Admin wäre das Register
  unbenutzbar.
