# Vorschlag papaia 0005: Zertifikate der PKI für das Profil `assist`

**Stand des Ziels:** Vorschlag CORE-P02 (PKI der Plattform, Vertrag
`papaia.platform-pki/1`), noch nicht im Kern. **Patch:** keiner.

## Anliegen

Assist ist ein Kernprofil, kein Add-on mit `papaia-app.yaml`. Damit die
geplante PKI-Komponente des Kerns auch für Assist Zertifikate ausstellt, soll
das Profil `assist` seine Anforderung im selben Format wie der Schlüssel
`pki:` eines Add-on-Manifests mitbringen:
[`docker/assist/pki.yaml`](../../../docker/assist/pki.yaml).

## Vorschlag

1. Die PKI-Komponente liest für Kernprofile eine Anforderung im Format von
   `pki.services[]` (`name`, `uid`, `server.dns`, `client`) und schreibt sie
   unter `<PAPAIA_PKI_DIR>/papaia-assist/<dienst>/`.
2. Die Compose-Datei des Profils (Vorschlag papaia 0001) bindet je Dienst
   nur dessen Verzeichnis schreibgeschützt ein, etwa unter
   `/etc/papaia-assist/tls`, und gibt `PAPAIA_PKI_DIR` als Wurzel weiter, unter
   der dieses Verzeichnis liegt.
3. Nach einer Erneuerung reicht bei Assist das Hochzählen von `generation`:
   Die Dienste laden die Dateien selbst neu. Ein Neustart schadet nicht.

## Was Assist schon tut (ADR 0037)

- `PAPAIA_PKI_DIR` leer: keine Änderung.
- Gesetzt: TLS 1.3 an jedem Dienst, Client-Zertifikat zu den anderen Diensten,
  Datenbank mit `sslmode=verify-full`, Start verweigert bei fehlenden Dateien.
- Eine eigene Zertifizierungsstelle betreibt Assist nicht.
