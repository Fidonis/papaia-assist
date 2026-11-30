# Vorschlag papaia-flow 0008: Vertrag der Benachrichtigung über `webhook` schärfen

**Stand des Ziels:** papaia-flow `70080a3` (Branch `feat/notify-versions-addon-links`).
**Patch:** keiner. **Status:** in Flow umgesetzt (Vertragsdokument in `3a3e258`,
Flow ADR 0120), über Pull Request #1 auf Flows `main` (`e9fab23`).

Beim Bau der empfangenden Seite (ADR 0034) wurde
`docs/providers/notification-webhook.md` mit dem sendenden Code verglichen
(`notifications.py`, Anbieter `http`, `signing.py`). Widersprüche gab es
keine. Drei Punkte sagt der Code, das Dokument aber nicht oder nur im
Beispiel:

1. **`webhook-id` ist die `id` des Umschlags.** Der Anbieter `http` signiert
   mit `msg_id=data["id"]`. Das Dokument zeigt das nur im Beispiel. Assist
   weist ein Ereignis ab, dessen `id` nicht die signierte `webhook-id` ist
   (422). Vorschlag: als Satz in „Checking the signature“ aufnehmen.
2. **Zieladresse.** Das Dokument verlangt „https, a name the egress rules of
   the connection allow“. Der Code weist zusätzlich Namen ohne Punkt, die
   Endungen `.internal`, `.local`, `.localhost`, `.localdomain`, `.home.arpa`
   und nicht öffentliche Adressen ab. Ein Dienstname im internen Netz ist als
   Ziel also nicht möglich. Vorschlag: in „Setting the channel up“ nennen.
3. **Kennung der Person.** Das Dokument nennt „the stable id of the identity
   provider or of SCIM“. Assist kennt Personen nur unter der Kennung des
   Anmeldedienstes (`sub`, in Flow `person_id` nach ADR 0069). Weicht eine
   Kennung aus SCIM davon ab, findet Assist die Person nicht und antwortet
   404. Vorschlag: festlegen, dass der Kanal `webhook` die Kennung des
   Anmeldedienstes sendet, oder das Feld benennen, das sie trägt.

**Bis zur Annahme:** Assist hält sich an das Verhalten des Codes. Geprüft ist
das gegen einen Nachbau des Absenders, nicht am lebenden System.

**Umsetzung in Flow (20.11.2026, geprüft am Branch):**
`docs/providers/notification-webhook.md` nennt jetzt alle drei Punkte:

1. Der Kopf `webhook-id` ist immer die `id` des Umschlags; ein Empfänger darf
   ein Ereignis abweisen, bei dem das nicht gilt.
2. Die Regel für Ziele steht vollständig im Abschnitt „Setting the channel
   up“. Ein Empfänger ohne solche Adresse, etwa `assist-api` in derselben
   Installation, wird über ein internes Ziel erreicht, das eine zweite Person
   für genau diesen Kanal freigibt (Flow ADR 0120).
3. `data.person` ist immer Flows Kennung der Person, also die Kennung beim
   Anmeldedienst (Anspruch `person_id`); `external_id` des Verzeichnisses
   wird nie gesendet. Bei der Quelle `scim` ist es das gelieferte
   `externalId`, das Flow nicht prüfen kann; weicht es ab, darf der Empfänger
   mit 404 antworten.

Flow ADR 0120 vermerkt, dass die Antwort nicht an dieses Repository gesandt
wurde. Flows Seite ist gegen Nachbau geprüft; eine Zustellung an ein
laufendes Assist hat nicht stattgefunden.
