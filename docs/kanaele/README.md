# Kanal-Steckbriefe (OS-08)

Stand der technischen Prüfung: 17.11.2026. Die Nutzungsbedingungen der Betreiber
sind nach Heft Abschnitt 15 zusammengefasst; ihre rechtliche Prüfung steht aus und
braucht Dritte (siehe `docs/spec/STATUS.md`). Kein Kanal im Lieferumfang nutzt eine
inoffizielle Schnittstelle. In jedem Kanal hat die Assistenz ein eigenes Konto.

| Kanal | Anbindung im Modul | Prüfsuite des Kanalvertrags | Vertrauen, Obergrenze | Bedingungen (Heft 15) | Release |
| --- | --- | --- | --- | --- | --- |
| Web-Arbeitsplatz | angemeldete Sitzung | entfällt (kein Gruppenraum) | hoch; bis `confidential` | eigene Software | 1.0 |
| E-Mail | eigene Adresse; Eingang über den Anbieter `mail` von Flow (Vorschlag Flow 0003, nicht angenommen), Prüfregeln `app/core/mail_rules.py` | entfällt; T-07-Regeln getestet | niedrig bei `dmarc=pass`; nach außen nur `public` oder Freigabe | Mailserver des Kunden | 1.0 |
| Microsoft Teams | Bot über den Bot-Dienst des Herstellers; Eingang mit signiertem Token (`app/channels/webhooks.py`) | nur gegen Nachbau geprüft, kein Mandant | mittel; Drittanbieter, bis `internal` | Registrierung beim Bot-Dienst, von außen erreichbarer HTTPS-Endpunkt; ohne erweiterte Rechte nur Erwähnungen und Direktnachrichten | 1.0 |
| Zulip | Bot-Konto; ausgehender Webhook für Erwähnungen und Direktnachrichten, generisches Konto nur für den aufmerksamen Modus (`app/channels/zulip.py`) | bestanden am Testserver Zulip 11.6 | mittel; bis `confidential` | Apache-2.0, Server des Kunden | 1.0 |
| Rocket.Chat | Bot-Konto über REST; Nachrichtenkennung vom Client gesetzt (`app/channels/webhooks.py`) | nur gegen Nachbau geprüft, kein Testserver eingerichtet | mittel; bis `confidential` | Planbedingungen des Herstellers wechselnd; Community-Ausgabe MIT | 1.0 |
| Matrix | eigenes Konto am Heimserver (`app/channels/matrix.py`) | bestanden am Testserver Conduit 0.10.17; verschlüsselte Räume nicht geprüft | mittel; bis `confidential` | Heimserver des Kunden; Brücken außerhalb der Supportzusage | 1.0 |
| Nextcloud Talk | Webhook-Bot mit HMAC-SHA256 (`app/channels/webhooks.py`); Abruf und Senden über die Chat-Schnittstelle (`app/channels/talk.py`) | bestanden am Testserver Nextcloud 32.0.15 / Talk 22.0.20 | mittel; bis `confidential` | Installation durch den Administrator (`occ talk:bot:install`), Freischaltung je Raum; Bots beginnen keine Direktnachricht | 1.0 |
| Mattermost | nicht gebaut | — | mittel; bis `confidential` | — | 1.1 |
| Slack | nicht gebaut | — | mittel; Drittanbieter, bis `internal` | — | 1.1 |

Signal bleibt experimentell und ist nicht gebaut; WhatsApp ist nicht im Umfang
(Heft 15).

## Abweichungen vom Steckbrief des Hefts

- **Nextcloud Talk:** Die Prüfsuite lief über ein Benutzerkonto und die
  Chat-Schnittstelle, weil der Testserver keinen installierten Bot hat. Den Eingang
  über den Webhook-Bot decken die Signaturprüfung und die Abbildung der Ereignisse
  ab, getestet gegen feste Nutzlasten.
- **Zulip** und **Talk** haben kein Metadatenfeld. Die maschinenlesbare
  Kennzeichnung (DS-02) gibt es dort nur über den Anzeigenamen und den Hinweis in
  der ersten Nachricht.
- **Zulip** hat keinen Idempotenzschlüssel beim Senden. Der Anbieter hält seine
  Sendungen je Schlüssel selbst fest. Doppelte Außenwirkung verhindert außerdem
  `Outbox` (FA-06).
