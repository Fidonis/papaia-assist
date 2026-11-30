# Vorschlag papaia-flow 0003: Anbieter `mail`

**Stand des Ziels:** papaia-flow `fe5c678`. **Patch:** keiner. **Status:** nicht angenommen.

Flow beschreibt einen Anbieter `mail` (Senkenregel SE-44, `dmarc=pass` nach
SE-41), baut ihn aber noch nicht. Der Assistent braucht für FA-10 den Eingang von
Mails. Vorschlag: Flow baut den Anbieter `mail` mit IMAP-Eingang je
Funktionspostfach und SMTP-Ausgang nach SE-44; Ereignis
`papaia.flow.mail.received.v1` mit Kopfzeilen, `Authentication-Results` und Verweis
auf den Inhalt statt Inhalt.

**Bis zur Annahme:** eigener Mail-Eingang im Assistenten hinter dem Schalter
`ASSIST_MAIL_INGEST_LOCAL` mit denselben Prüfungen.
