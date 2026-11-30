# Vorschlag papaia-flow 0002: Freigabewege, Wirkungsklassen, Gesprächsprofil, Pforte als Anbieter

**Stand des Ziels:** papaia-flow `fe5c678`. **Patch:** keiner; die Änderungen
berühren Entscheidungen (ADR) in Flow und werden erst nach deren Annahme als Patch
ausgearbeitet. **Status:** nicht angenommen.

| Punkt | Heft | Inhalt | Schalter im Assistenten |
| --- | --- | --- | --- |
| a | E18, SE-22 | Zweiter Freigabeweg: Bestätigung im Chat über eine Karte der Pforte, gebunden an den Hash der Parameter (gemessen in S8). Erweitert Flow SE-48. Dazu ein REST-Endpunkt zum Entscheiden einer Freigabeaufgabe, den heute nur die Oberfläche hat. | `ASSIST_FLOW_CHAT_APPROVAL` |
| b | E5 | Wirkungsklasse „eigener Bereich“ (Postfach, Kalender, Aufgaben der Person). | `ASSIST_FLOW_PRIVATE_SCOPE` |
| c | AR-01 | Gesprächsprofil im Anbieter-Vertrag v1: Ereignisse Nachricht, Änderung, Beitritt, Austritt; Aktionen Senden, Reagieren, Mitgliederliste; Pflichtfelder nach MP-S4. | `ASSIST_FLOW_CONVERSATION` |
| d | AR-17 | `assist-gate` als Aktions-Anbieter, damit Abläufe Schritte über die Pforte ausführen. | `ASSIST_FLOW_PROVIDER` |
| e | SE-27 | Bausteine nach der Senkenregel SE-44. | `ASSIST_FLOW_TEMPLATES` |

Bis zur Annahme gilt AN7 als offen: Freigaben im Chat und Bausteine bleiben auf
den eigenen Bereich und den eigenen Raum beschränkt.
