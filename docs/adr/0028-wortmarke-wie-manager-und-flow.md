---
adr: 0028
title: Wortmarke wie Manager und Flow
status: Accepted
date: 2026-11-19
tags:
  - oberflaeche
  - marke
requirements: [AR-18, OS-07]
supersedes: null
superseded_by: null
---

# 0028. Wortmarke wie Manager und Flow

## Kontext

Die Seitenleiste von Assist zeigte als Wortmarke „Fidonis AI Plattform“ mit dem
Zusatz „Assistenz“. Manager und Flow zeigen dagegen das Zeichen, das Wort
„papaia“ mit dem Produktnamen und darunter „by Fidonis“; Name, Zusatz, Logo und
Hauptfarbe sind je Installation änderbar. Die Produktverantwortung hat am
19.11.2026 festgelegt, dass Assist standardmäßig „papaia Assist by Fidonis“
heißt, analog zu den anderen Modulen (D29).

## Entscheidung

1. Die Seitenleiste zeigt das Zeichen, „papaia“ mit dem Produkt „Assist“ und
   darunter „by Fidonis“. Der Seitentitel endet auf „· papaia Assist“.
2. Eine Installation ändert den Namen mit `ASSIST_BRAND_NAME` und den Zusatz
   mit `ASSIST_BRAND_TAGLINE`. Ein leerer oder fehlender Name heißt Standard; ein
   fehlender Zusatz heißt Standard, ein leerer blendet die zweite Zeile aus.
   `.env.example` trägt die Standardwerte. Steuerzeichen werden entfernt, die Längen sind
   wie im Manager begrenzt (40 und 60 Zeichen).
3. Der Produktname „Assist“ bleibt fest, damit die Module in der Leiste
   unterscheidbar bleiben.
4. Im Fließtext von Spezifikation, ADRs und Berichten heißt die Plattform
   weiter „Fidonis AI Plattform“. Die Wortmarke ist ein Markenzeichen der
   Oberfläche, kein Fließtext.

## Folgen

- **Positiv**: Assist sieht neben Manager und Flow wie ein Teil derselben
  Plattform aus.
- **Negativ**: Logo und Hauptfarbe sind noch nicht einstellbar. Sie kommen
  mit einer gemeinsamen Quelle der Plattform für das Erscheinungsbild; heute
  hat jedes Modul seine eigene Einstellung.
- **Offen**: Namensrecherche für „papaia“ und „Assist“ (OS-07) steht aus.

## Verworfene Alternativen

- **Einstellung über die Oberfläche wie im Manager** — Assist hat keine
  Admin-Seite für die Installation; bis zur gemeinsamen Quelle reicht die
  Einstellung über die Umgebung.
