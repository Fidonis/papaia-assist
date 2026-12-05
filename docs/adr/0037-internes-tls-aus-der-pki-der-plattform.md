---
adr: 0037
title: Internes TLS aus der PKI der Plattform
status: Proposed
date: 2026-11-20
tags:
  - betrieb
  - sicherheit
requirements: [OP-01, OP-11]
supersedes: null
superseded_by: null
---

# 0037. Internes TLS aus der PKI der Plattform

## Kontext

Das Sicherheitsprofil `kritis` verlangt TLS auf jeder internen Verbindung.
Studio hat dafür einen Vertrag beschrieben (`papaia.platform-pki/1`, Studio
ADR-0073) und dem Kern eine PKI-Komponente vorgeschlagen (CORE-P02): eine
Zertifizierungsstelle je Installation, deren Schlüssel nie in einem
Laufzeit-Container liegt; die Module lesen nur Dateien unter
`<PAPAIA_PKI_DIR>/<modul>/<dienst>/`. Die Produktverantwortung hat festgelegt:
Assist nutzt nur diesen Vertrag, betreibt keine eigene Zertifizierungsstelle,
und ohne `PAPAIA_PKI_DIR` ändert sich nichts.

## Entscheidung

1. **Nur lesen.** Modulname `papaia-assist`, je Dienst ein Verzeichnis mit
   `ca.crt`, `tls.crt`, `tls.key`, `client.crt`, `client.key`, `generation`.
   `PAPAIA_PKI_DIR` leer oder nicht gesetzt: alles wie bisher.
2. **Gesetzt** gilt für jeden Dienst (`assist-api`, `assist-core`,
   `assist-gate`, `assist-reader`; `assist-migrate` nur als Client):
   - Er lauscht mit TLS 1.3 und seinem Serverzertifikat auf Port 8080. Ein
     Client-Zertifikat wird erbeten, nicht verlangt: `assist-api` erreicht der
     Reverse-Proxy ohne; wer ruft, weist sich wie bisher mit signierten
     Anfragen aus.
   - Ausnahme `assist-api`, Port 8080: Er ist der Weg des Reverse-Proxys und
     des Katalogs des Kerns. Der Kern spricht zu Modulen TLS nur im Profil
     `kritis` und setzt `PAPAIA_PKI_DIR` in jedem Profil; Port 8080 folgt
     deshalb dem Profil (`kritis` TLS, `standard` HTTP). Die Dienste von
     Assist erreichen `assist-api` auf Port 8081, dort mit TLS (#9).
   - Zu anderen Diensten von Assist (`ASSIST_GATE_URL`, `ASSIST_CORE_URL` mit
     `https`) prüft er gegen das Bündel und zeigt sein Client-Zertifikat.
   - Die Datenbank-URLs bekommen `sslmode=verify-full`, `sslrootcert` und das
     Client-Paar; eine schwächere ausdrückliche Angabe hält den Start an.
   - Fehlt eine Datei oder passt ein Paar nicht, startet der Dienst nicht.
3. **Erneuerung.** Ändert sich `generation`, lädt der Dienst die Dateien in
   dieselben TLS-Kontexte neu; neue Verbindungen nutzen sie ohne Neustart.
   Geprüft wird zu Beginn eines eingehenden Handshakes, höchstens alle 30
   Sekunden, ohne eigenen Zeitgeber (FA-61). Ein halb geschriebener Satz behält die alten
   Zertifikate bis zur nächsten Runde. Ein Neustart durch den Kern schadet
   nicht.
4. **Anforderung.** Assist hat kein Add-on-Manifest. Die Anforderung steht im
   Format von `pki:` in `docker/assist/pki.yaml`; der Kern soll sie für das
   Profil lesen (Vorschlag papaia 0005).

## Folgen

- **Positiv**: Eine Zertifizierungsstelle für die ganze Plattform, auch eine
  des Unternehmens, ohne Änderung an Assist.
- **Positiv**: Erneuerte Zertifikate wirken ohne Neustart.
- **Negativ**: Ohne die Kernkomponente muss der Betrieb die Dateien selbst
  liefern, bis CORE-P02 umgesetzt ist.
- **Negativ**: Client-Zertifikate werden nicht erzwungen; die Kennung der
  Aufrufer bleibt die Signatur der Anfrage.
- **Neutral**: Verbindungen zu Diensten außerhalb von Assist (Verbindungsregister,
  Flow, Werkzeugserver, Kanal-Anbieter) behalten ihre eigenen Einstellungen.

## Verworfene Alternativen

- **Eigene Zertifizierungsstelle in einem Init-Dienst** — von der
  Produktverantwortung ausgeschlossen; ein Schlüssel neben dem Modul.
- **Nur Neustart bei Erneuerung** — möglich, aber der Vertrag erlaubt das
  Beobachten von `generation`, und es spart eine Unterbrechung.

## Rangfolge (Heft 7)

Vertraulichkeit, dann Verlässlichkeit und Einrichtungsaufwand.

## Verweise

- Studio ADR-0073, Vertrag `papaia.platform-pki/1`, CORE-P02; Vorschlag
  papaia 0005.
- Nachweis mit Dateien im Format des Vertrags, nicht an der PKI-Komponente:
  `tests/unit/test_pki.py`.
