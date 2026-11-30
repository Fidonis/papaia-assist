# Vorschlag papaia 0006: Abgeschottetes Lesenetz eines Add-ons

**Stand des Ziels:** papaia `releases/1.10.0` (Vertragsgeneration 16, übernommen).
**Patch:** keiner.

## Anliegen

Der Leser von Assist (`assist-reader`) liest fremde Inhalte ohne Zugangsdaten
und gibt nur schemageprüfte Auszüge weiter. Seine Regel (AR-04, OP-02; Prüfung
`assist doctor --network`, `src/app/ops/network.py`): Er sitzt nur auf internen
Netzen und teilt sie mit nichts außer dem Modell-Gateway LiteLLM.

Ein Add-on der Generation 12 hat genau ein Netz, an das der Kern Dienste
anhängt: `networks.app_network` mit `networks.attach`. Hängt der Kern LiteLLM
dort an, teilt der Leser dieses Netz mit allen anderen Diensten des Add-ons und
mit allen angehängten Kerndiensten (Proxy, Identitätsanbieter, Audit,
Mail-Relay). Die Regel ist damit im Add-on nicht erfüllbar.

## Vorschlag

1. Ein Add-on darf zusätzlich zu `app_network` benannte, interne Netze
   erklären, an die der Kern genau die genannten Kerndienste anhängt, zum
   Beispiel:

   ```yaml
   networks:
     app_network: "${PAPAIA_PROJECT:-papaia}-papaia-assist-net"
     attach: [nginx-proxy-manager, keycloak, litellm, papaia-audit, smtp-relay]
     isolated:
       - network: "${PAPAIA_PROJECT:-papaia}-papaia-assist-reader-net"
         attach: [litellm]
   ```

2. Die Override-Erzeugung (`tools/lib/gen_override.py`) hängt die genannten
   Dienste an jedes dieser Netze an; die Prüfung der Kompatibilität
   (`tools/lib/compat.py`) verlangt `internal: true` in der Compose-Datei des
   Add-ons und lässt dort nur Kerndienste zu, die der Kern ohnehin anhängen
   darf.
3. Neue Vertragsgeneration; ältere Kerne verweigern ein Add-on mit
   `networks.isolated`.

## Stand

Übernommen in papaia `releases/1.10.0` als Vertragsgeneration 16
(`networks.isolated`, papaia ADR 0026): Der Kern hängt an jedes erklärte Netz
nur `litellm` an und verweigert ein Netz, das in der Compose-Datei nicht
`internal: true` ist. Das Add-on `deploy/papaia-addon/` liefert `assist-reader`
damit aus (ADR 0064): `assist-reader-net` mit LiteLLM allein,
`assist-reader-call` mit `assist-core` allein. Die Prüfungen stehen in
`tests/repo/test_reader_isolation.py`.
