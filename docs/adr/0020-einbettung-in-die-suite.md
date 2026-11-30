---
adr: 0020
title: Einbettung in die Suite der Fidonis AI Plattform
status: Proposed
date: 2026-11-18
tags:
  - architektur
  - integration
  - verbindungen
requirements: [AR-12, AR-17, FA-03, FA-05, FA-10, FA-75, OP-08, SE-24]
supersedes: null
superseded_by: null
---

# 0020. Einbettung in die Suite der Fidonis AI Plattform

## Kontext

Die Produktverantwortung verlangt am 18.11.2026, dass Flow, Studio, Data und der
Assistent als zusammengehörige Dienste der Plattform erscheinen, in der
Technik wie in der Bedienung. Sie hat dazu entschieden:

1. Der Assistent bleibt ein Kernprofil (Lastenheft E8).
2. Matrix fällt aus dem Standardweg. Zuerst gibt es ein eigenes Chatfenster
   auf der Seite des Assistenten. Kanäle wie Matrix, Telegram oder E-Mail
   kommen später als Add-ons.
3. Änderungen in den anderen Repositories der Plattform sind erlaubt, je
   Änderung auf einem eigenen Branch.
4. Eine Person trägt ihr eigenes Postfach- oder Kalenderkonto selbst ein,
   auf einem Server, den der Admin einmal freigegeben hat. Ein Konto,
   eingetragen in einem Dienst, steht allen Diensten zur Verfügung, unter
   denselben Rechten.
5. Der Standardname der Assistenz ist „Fido“. Er ist änderbar.
6. Grundsatzänderungen sind erlaubt, wenn sie zu Flow und Studio passen.

Bestand am 18.11.2026 (gelesen in den Repositories, Stand der Arbeitskopien):

| Dienst | Verbindungen | Zugangsdaten | Person | Oberfläche |
|---|---|---|---|---|
| Flow | freigegebene Objekte (Flow ADR 0052) | eigener Speicher mit Umschlagverschlüsselung (ADR 0051), versiegelte Übergabe je Aufruf (ADR 0053) | `person_id` | eigener Editor |
| Studio | Katalog des Admins: MCP-Server, Datenquellen, Modelle | Verweise auf Umgebung oder Datei | `sub`, `person_id` wahlweise | eigene Konsole (Studio ADR 0024) |
| Data (geplant) | die von Flow | im Speicher von Flow | `person_id` | Kopie der Studio-Konsole |
| Assist | IMAP aus der Umgebung | Umgebung | `sub` | Seiten im Stil des Managers |

Keine Oberfläche verweist auf eine andere. Kein Dokument schlägt ein
gemeinsames Register vor. Flow ist ein optionales Profil; ein Register in
Flow stünde ohne Flow nicht zur Verfügung.

## Entscheidung

1. **Verbindungsregister im Kern.** Der Kern `papaia` bekommt einen Dienst
   für Verbindungen. Er kennt zwei Objekte:
   - **Zielfreigabe:** Protokoll (`imap`, `caldav`, `smtp`, `sql`, `rest`,
     `mcp`), Host und Port, höchste Datenklasse, zugelassene Gruppen. Der Admin
     legt sie an, eine zweite Person gibt sie frei wie in Flow ADR 0052.
   - **Konto:** Eigner ist eine Person (`person_id`), ein Team oder die Firma.
     Jedes Konto gehört zu einer Zielfreigabe. Ein persönliches Konto auf
     einer freigegebenen Zielfreigabe braucht keine weitere Freigabe. Ein
     Konto auf einem nicht freigegebenen Ziel gibt es nicht; die Person
     beantragt die Zielfreigabe.
   - **Zugangsdaten** sind nur schreibbar und liegen mit
     Umschlagverschlüsselung im Register. Ein Dienst bekommt sie nur
     versiegelt für einen Aufruf, nach der Bauweise von Flow ADR 0051 und
     0053. Für Ziele mit Token-Austausch (MCP-Server, Studio `token_exchange`)
     speichert das Register kein Geheimnis, nur Zielgruppe und Austauschweg.
2. **Nutzung im Namen der Person.** Ein Dienst nutzt ein persönliches Konto
   nur im Namen seines Eigners. Er weist das mit dem ausgetauschten Token der
   Person nach (`person_id`, Flow CORE-P01). Team- und Firmenkonten nutzt ein
   Dienst für Personen der zugelassenen Gruppen. Jede Übergabe steht im
   Journal des Registers, ohne Inhalt.
3. **Entkopplung.** Das Register ist eine weitere
   Quelle. Flow liest Geheimnisse daraus über seine Schnittstelle für externe
   Speicher (Flow ADR 0051, `SecretProvider`) und behält seinen eigenen
   Speicher. Fehlt das Register, arbeitet jeder Dienst wie vorher. Freigaben
   für Abläufe bleiben in Flow.
4. **Der Assistent speichert keine Zugangsdaten mehr.** Postfach und
   Kalender liest er über Konten des Registers. Der bisherige IMAP-Zugang aus
   der Umgebung bleibt nur für die Entwicklung, hinter einem Schalter.
5. **Sichtbare Suite.** Der Kern veröffentlicht die installierten Dienste
   als Dokument (Name, Adresse, Symbolwort). Jede Oberfläche zeigt daraus
   dieselbe Leiste zum Wechseln. „Meine Verbindungen“ gibt es einmal, im
   Register.
6. **Assistent:**
   - Standardname Fido. Die Person benennt ihre Assistenz in den
     Einstellungen um, der Admin die Team- und Funktionsassistenzen. Nach
     einer Umbenennung gelten der neue Name und die Rufnamen sofort. In
     jedem Raum stellt sich die Assistenz neu vor (FA-03, FA-05).
   - Eigenes Chatfenster auf der Seite des Assistenten als erster Kanal.
   - Modelle über einen eigenen Gateway-Schlüssel des Moduls (Flow SUITE-P04,
     FA-75).
   - Bindungen der Pforte dauerhaft und an den Lauf von Flow gebunden (Flow
     ASSIST-P01).

## Folgen

- **Positiv:**
  - Ein Konto, einmal eingetragen, gilt überall.
  - Zugangsdaten liegen an einer Stelle mit einer Bauweise.
  - Die Person sieht die Suite als ein Produkt.
- **Negativ:**
  - Der Kern wächst um einen Dienst mit Datenbank.
  - Flow, Studio und Data müssen nachziehen. Bis dahin gibt es zwei Wege.
  - Die versiegelte Übergabe braucht für jeden Dienst eine eigene Identität
    beim Register.

## Verworfene Alternativen

- **Register in Flow:** Flow ist optional. Ohne Flow hätte der Assistent
  keine Konten.
- **Register im Manager:** Der Manager ist eine Verwaltungsoberfläche und
  optional, kein Dienst für Laufzeitzugriffe.
- **Register in Assist:** Dann wäre der Assistent Pflicht für Flow und Studio.
- **Externer Speicher (OpenBao) als einziges Register:** Er kennt weder
  Zielfreigaben noch Eigner noch Gruppen. Er bleibt als Speicher hinter dem
  Register möglich.

## Rangfolge (Heft 7)

Rechtetreue und Vertraulichkeit: ein Ort für Zugangsdaten, Nutzung nur im
Namen des Eigners. Danach Nutzen und Einrichtungsaufwand.

## Verweise

- Flow ADR 0051, 0052, 0053; Flow-Vorschläge CORE-P01, SUITE-P04, ASSIST-P01,
  STUDIO-P01 (`papaia-flow/docs/upstream/`).
- Studio ADR 0024 (Konsole), Studio-Spezifikation Abschnitt 4 (Konnektoren).
- Data ADR 0004 (Schnittstellen zu Flow und Studio).
