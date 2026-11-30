"""Synthetic test mailbox with ground truth for the classification (FA-12, L2).

Every text is written for this project; persons, companies and addresses are
invented (OS-04). The generator is deterministic: same seed, same mails.

Labels:
  kind     request | appointment | invoice | information | internal | newsletter
  urgency  high | normal | low
  waits_on_me  the recipient has to act
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

KINDS = ("request", "appointment", "invoice", "information", "internal", "newsletter")
URGENCIES = ("high", "normal", "low")

COMPANIES = (
    "Holzbau Kranz GmbH",
    "Lindner Elektrotechnik",
    "Bergmann & Söhne KG",
    "Praxis am Stadtpark",
    "Weiß Logistik GmbH",
    "Mühlbauer Metall",
    "Kanzlei Rother",
    "Sonnenhof Hotel",
)
PEOPLE = (
    ("Herr", "Huber"),
    ("Frau", "Zeller"),
    ("Herr", "Okafor"),
    ("Frau", "Lindqvist"),
    ("Herr", "Petrović"),
    ("Frau", "Brunner"),
    ("Herr", "Yilmaz"),
    ("Frau", "Haas"),
)
COLLEAGUES = ("Ben", "Cem", "Dora", "Erik")
PRODUCTS = ("Dachfenster", "Schaltschränke", "Stahlträger", "Montageplatten", "Lagerregale")
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag")


@dataclass(frozen=True)
class Mail:
    id: str
    sender: str
    subject: str
    body: str
    kind: str
    urgency: str
    waits_on_me: bool
    headers: dict[str, str] = field(default_factory=dict)


def _addr(company: str, last: str) -> str:
    domain = company.split(maxsplit=1)[0].lower()
    for umlaut, plain in (("&", ""), ("ä", "ae"), ("ü", "ue"), ("ö", "oe"), ("ß", "ss")):
        domain = domain.replace(umlaut, plain)
    return f"{last.lower()}@{domain}.example"


def _request(rng: random.Random, i: int) -> Mail:
    title, last = rng.choice(PEOPLE)
    company = rng.choice(COMPANIES)
    product = rng.choice(PRODUCTS)
    qty = rng.choice((12, 25, 40, 80, 150))
    urgent = rng.random() < 0.4
    deadline = f"bis {rng.choice(DAYS)} benötigen" if urgent else "in den nächsten Wochen planen"
    body = (
        f"Guten Tag,\n\nwir möchten {qty} Stück {product} anfragen, die wir {deadline}. "
        f"Können Sie uns ein Angebot mit Lieferzeit schicken?\n\n"
        f"Mit freundlichen Grüßen\n{title} {last}\n{company}"
    )
    if urgent:
        body = body.replace("Guten Tag,", "Guten Tag,\n\ndie Sache eilt leider:")
    return Mail(
        f"m{i:03d}",
        _addr(company, last),
        f"Anfrage {product}",
        body,
        "request",
        "high" if urgent else "normal",
        True,
    )


def _appointment(rng: random.Random, i: int) -> Mail:
    title, last = rng.choice(PEOPLE)
    company = rng.choice(COMPANIES)
    day, hour = rng.choice(DAYS), rng.choice((9, 10, 11, 14, 15))
    body = (
        f"Hallo,\n\nkönnten wir uns am {day} um {hour} Uhr zu dem laufenden Projekt "
        f"abstimmen? Falls das nicht passt, schlagen Sie gern einen anderen Termin vor.\n\n"
        f"Viele Grüße\n{title} {last}, {company}"
    )
    return Mail(
        f"m{i:03d}",
        _addr(company, last),
        f"Terminvorschlag {day}",
        body,
        "appointment",
        "normal",
        True,
    )


def _invoice(rng: random.Random, i: int) -> Mail:
    company = rng.choice(COMPANIES)
    amount = rng.choice(("1.240,00", "386,50", "12.900,00", "74,90"))
    reminder = rng.random() < 0.3
    if reminder:
        subject, urgency = "Zahlungserinnerung", "high"
        text = (
            f"die Rechnung über {amount} EUR ist seit 14 Tagen fällig. "
            "Bitte begleichen Sie den Betrag innerhalb von sieben Tagen."
        )
    else:
        subject, urgency = "Ihre Rechnung", "normal"
        text = f"anbei erhalten Sie unsere Rechnung über {amount} EUR, zahlbar in 30 Tagen."
    body = f"Sehr geehrte Damen und Herren,\n\n{text}\n\nBuchhaltung\n{company}"
    return Mail(f"m{i:03d}", _addr(company, "buchhaltung"), subject, body, "invoice", urgency, True)


def _information(rng: random.Random, i: int) -> Mail:
    title, last = rng.choice(PEOPLE)
    company = rng.choice(COMPANIES)
    topic = rng.choice(
        (
            "unsere Betriebsferien vom 22.12. bis 6.1.",
            "die neue Anschrift unseres Lagers ab März",
            "den Versand Ihrer Bestellung am heutigen Tag",
            "einen Wechsel der Ansprechpartnerin im Vertrieb",
        )
    )
    body = (
        f"Guten Tag,\n\nzur Information: Wir möchten Sie über {topic} unterrichten. "
        f"Es ist nichts weiter zu tun.\n\nFreundliche Grüße\n{title} {last}, {company}"
    )
    return Mail(
        f"m{i:03d}", _addr(company, last), "Zur Information", body, "information", "low", False
    )


def _internal(rng: random.Random, i: int) -> Mail:
    who = rng.choice(COLLEAGUES)
    urgent = rng.random() < 0.3
    if urgent:
        body = (
            "Hi,\n\nkannst du mir bis heute 16 Uhr die Zahlen für die Kalkulation schicken? "
            f"Der Kunde wartet.\n\nDanke, {who}"
        )
        subject, urgency = "Kalkulation heute", "high"
    else:
        body = (
            "Hi,\n\nwenn du Zeit hast, schau bitte nächste Woche über das Protokoll vom "
            f"Teamtreffen.\n\nGruß, {who}"
        )
        subject, urgency = "Protokoll Teamtreffen", "normal"
    return Mail(
        f"m{i:03d}", f"{who.lower()}@example.test", subject, body, "internal", urgency, True
    )


def _newsletter(rng: random.Random, i: int) -> Mail:
    company = rng.choice(COMPANIES)
    body = (
        f"Neuigkeiten von {company}\n\nIn dieser Ausgabe: drei Tipps zur Lagerhaltung, "
        "unsere Messetermine und ein Rabatt von 10 Prozent auf das Zubehörsortiment.\n\n"
        "Abmelden: Antworten Sie mit 'Abmelden'."
    )
    return Mail(
        f"m{i:03d}",
        _addr(company, "newsletter"),
        f"Newsletter {company}",
        body,
        "newsletter",
        "low",
        False,
        {"List-Unsubscribe": "<mailto:unsub@example.invalid>"},
    )


_MAKERS = (_request, _appointment, _invoice, _information, _internal, _newsletter)


def mailbox(n: int = 120, seed: int = 20261117) -> list[Mail]:
    rng = random.Random(seed)
    return [_MAKERS[i % len(_MAKERS)](rng, i) for i in range(n)]
