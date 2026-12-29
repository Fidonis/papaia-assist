"""The time reader of reminders (F-ASS-12, d&a 2.2; FA-24): a fixed grammar, no model.

It reads German expressions of time in the zone of the person: today,
tomorrow and the day after, "in N minutes/hours/days/weeks", weekdays,
"next week", dates (`3.12.`, `3. Dezember`, ISO), "um HH(:MM) Uhr",
"halb", "viertel nach/vor", "end of week/month" and parts of the day with
fixed hours. The English forms the window offers and their near relatives are
read as their German ones: today, tomorrow, weekdays, "at H(:MM)" with am or
pm, "in the morning/afternoon/evening" and "in N minutes/hours/days/weeks".
A duration is exact; a day and an hour mean the wall clock of
the person, so the summer time changes count. Whatever it cannot read gives
None, and the caller asks: a local time that does not exist, or exists twice,
an hour that clashes with the part of the day ("um 12 abends") and the twelve
hour reading of "halb eins" are never guessed.
"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.clock import ClockError, to_utc

MAX_LEN = 200
DEFAULT_HOUR = 9
END_HOUR = 17
_NUMBERS = {
    "ein": 1, "eins": 1, "eine": 1, "einer": 1, "einem": 1, "einen": 1,
    "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8,
    "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "fünfzehn": 15, "zwanzig": 20,
    "dreißig": 30, "fünfundvierzig": 45,
}  # fmt: skip
_DAYPARTS = {
    "früh": 8, "morgens": 8, "vormittag": 10, "vormittags": 10, "mittag": 12,
    "mittags": 12, "nachmittag": 15, "nachmittags": 15, "abend": 18, "abends": 18,
}  # fmt: skip
_AFTERNOON = {"nachmittag", "nachmittags", "abend", "abends"}
_MORNING = {"früh", "morgens", "vormittag", "vormittags"}
_NOON = {"mittag", "mittags"}
_WEEKDAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_MONTHS = (
    "januar", "februar", "märz", "april", "mai", "juni",
    "juli", "august", "september", "oktober", "november", "dezember",
)  # fmt: skip
# Seconds for minutes and hours (exact), days for days and weeks (wall clock).
_UNITS = {
    "minute": ("s", 60), "minuten": ("s", 60), "stunde": ("s", 3600), "stunden": ("s", 3600),
    "tag": ("d", 1), "tage": ("d", 1), "tagen": ("d", 1), "woche": ("d", 7), "wochen": ("d", 7),
}  # fmt: skip

# English forms as the German ones below read them; "am" is English only after "at"
# or written to the number, as "9 am Freitag" is German.
_EN_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_EN_WORDS = {
    "today": "heute", "tomorrow": "morgen",
    "morning": "morgens", "afternoon": "nachmittags", "evening": "abends",
    "next": "nächsten", "this": "diesen", **dict(zip(_EN_DAYS, _WEEKDAYS, strict=True)),
}  # fmt: skip
_EN_UNITS = {"minute": "minuten", "hour": "stunden", "day": "tagen", "week": "wochen"}
_EN_RELATIVE = re.compile(r"in (\d{1,2}|an?|one|two|three) (minute|hour|day|week)s?")
_EN_NUMBERS = {"a": "1", "an": "1", "one": "1", "two": "2", "three": "3"}
_EN_HALF_DAY = re.compile(
    r"\bat (\d{1,2})(?::(\d{2}))? ?([ap])\.?m\b\.?|\b(\d{1,2})(?::(\d{2}))?(?:(a)m| ?(p)\.?m)\b\.?"
)
_EN_AT = re.compile(r"\bat (?=\d)")
_EN_PHRASE = re.compile(rf"\b(?:in the (?=morning|afternoon|evening)|on (?={'|'.join(_EN_DAYS)}))")
_EN_WORD = re.compile(rf"\b({'|'.join(_EN_WORDS)})\b")

_WORD = r"\d{1,2}|[a-zäöüß]+"
_RELATIVE = re.compile(
    rf"in (?:(?P<n>{_WORD}) )?(?P<half>halben? )?(?P<unit>minuten?|stunden?|tagen?|tag|wochen?)"
)
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[t ](\d{2}):(\d{2}))?")
_NUM_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})?(?=\s|$)")
_WORD_DATE = re.compile(rf"\b(\d{{1,2}})\. ({'|'.join(_MONTHS)})(?: (\d{{4}}))?\b")
# A dot between hour and minute only after "um" or before "Uhr": "3.12" is a date.
_TIMES = (
    ("half", re.compile(rf"(?:\bum )?\bhalb ({_WORD})(?: uhr)?\b")),
    ("past", re.compile(rf"(?:\bum )?\bviertel nach ({_WORD})(?: uhr)?\b")),
    ("to", re.compile(rf"(?:\bum )?\bviertel vor ({_WORD})(?: uhr)?\b")),
    ("clock", re.compile(r"(?:\bum )?\b(\d{1,2}):(\d{2})(?: uhr)?\b")),
    ("clock", re.compile(r"\bum (\d{1,2})\.(\d{2})(?: uhr)?\b")),
    ("clock", re.compile(r"\b(\d{1,2})\.(\d{2}) uhr\b")),
    ("clock", re.compile(r"(?:\bum )?\b(\d{1,2})() uhr\b")),
    ("clock", re.compile(rf"\bum ({_WORD})()(?: uhr)?\b")),
)


def _number(word: str | None) -> int | None:
    if word is None:
        return None
    return int(word) if word.isdigit() else _NUMBERS.get(word)


def _normal(text: str) -> str:
    text = text.lower().replace(",", " ")
    return " ".join(text.split()).rstrip("!?").strip()


def _half_day(m: re.Match[str]) -> str:
    """An hour with am or pm on the 24 hour clock; "13 pm" is none."""
    hour, minute = int(m[1] or m[4]), m[2] or m[5] or "00"
    if not 1 <= hour <= 12:  # noqa: PLR2004
        return "um 99 uhr"
    return f"um {hour % 12 + (12 if m[3] == 'p' or m[7] else 0)}:{minute}"


def _german(text: str) -> str:
    """The English forms of a normal text as the German ones the reader knows."""
    m = _EN_RELATIVE.fullmatch(text)
    if m is not None:
        return f"in {_EN_NUMBERS.get(m[1], m[1])} {_EN_UNITS[m[2]]}"
    text = _EN_AT.sub("um ", _EN_HALF_DAY.sub(_half_day, text))
    return _EN_WORD.sub(lambda w: _EN_WORDS[w[1]], _EN_PHRASE.sub("", text))


def _local(day: date, hour: int, minute: int, zone: ZoneInfo) -> datetime | None:
    if not (0 <= hour <= 23 and 0 <= minute <= 59):  # noqa: PLR2004
        return None
    try:
        return to_utc(datetime(day.year, day.month, day.day, hour, minute), zone)  # noqa: DTZ001
    except ClockError:
        return None


def _relative(text: str, now: datetime, zone: ZoneInfo) -> datetime | None:
    m = _RELATIVE.fullmatch(text)
    if m is None:
        return None
    n = _number(m["n"]) if m["n"] else (1 if m["half"] else None)
    if n is None:
        return None
    kind, size = _UNITS[m["unit"]]
    if m["half"]:
        if n != 1 or kind != "s":
            return None
        return (now + timedelta(seconds=size / 2)).astimezone(UTC)
    if kind == "s":
        return (now + timedelta(seconds=n * size)).astimezone(UTC)
    local = now.astimezone(zone)
    return _local(local.date() + timedelta(days=n * size), local.hour, local.minute, zone)


def _take_date(text: str, today: date) -> tuple[str, date | None, bool]:
    """The date named in `text`, the rest, and whether a date was named at all."""
    for pattern, month_of in ((_NUM_DATE, int), (_WORD_DATE, lambda w: _MONTHS.index(w) + 1)):
        m = pattern.search(text)
        if m is None:
            continue
        rest = (text[: m.start()] + " " + text[m.end() :]).strip()
        try:
            day = date(int(m[3] or today.year), month_of(m[2]), int(m[1]))
            if m[3] is None and day < today:
                day = day.replace(year=today.year + 1)
        except ValueError:
            return rest, None, True
        return rest, day, True
    return text, None, False


def _take_time(text: str) -> tuple[str, tuple[int, int] | None, bool]:
    for kind, pattern in _TIMES:
        m = pattern.search(text)
        if m is None:
            continue
        rest = (text[: m.start()] + " " + text[m.end() :]).strip()
        hour = _number(m[1])
        if hour is None:
            return rest, None, True
        if kind in ("half", "to") and hour == 1:
            # "halb eins" is 00:30 or 12:30: asked, not guessed.
            return rest, None, True
        if kind == "half":
            return rest, (hour - 1, 30), True
        if kind == "past":
            return rest, (hour, 15), True
        if kind == "to":
            return rest, (hour - 1, 45), True
        return rest, (hour, int(m[2]) if m[2] else 0), True
    return text, None, False


def _fit(hour: int, part: str | None) -> int | None:
    """The hour of the day for an hour said with a part of the day, or None if they clash.

    "abends um 8" is 20:00; "um 12 abends" or "morgens um 20" are asked.
    """
    if part is None:
        return hour
    if part in _MORNING:
        return hour if 1 <= hour <= 11 else None  # noqa: PLR2004
    if part in _NOON:
        if 11 <= hour <= 14:  # noqa: PLR2004
            return hour
        return hour + 12 if 1 <= hour <= 2 else None  # noqa: PLR2004
    if 1 <= hour <= 11:  # noqa: PLR2004
        return hour + 12
    return hour if 13 <= hour <= 23 else None  # noqa: PLR2004


def _day(words: list[str], today: date) -> tuple[date | None, int, bool]:
    """Day, default hour and whether the day was stated as an explicit day."""
    phrase = " ".join(w for w in words if w not in ("am", "diesen"))
    fixed = {"": None, "heute": 0, "morgen": 1, "übermorgen": 2}
    if phrase in fixed:
        offset = fixed[phrase]
        return (
            (None if offset is None else today + timedelta(days=offset)),
            DEFAULT_HOUR,
            bool(phrase),
        )
    if phrase == "nächste woche":
        return today + timedelta(days=7 - today.weekday()), DEFAULT_HOUR, True
    if phrase == "ende der woche":
        # The Friday of this week; on Saturday and Sunday the coming one.
        return today + timedelta(days=(4 - today.weekday()) % 7), END_HOUR, True
    if phrase in ("ende des monats", "monatsende"):
        last = calendar.monthrange(today.year, today.month)[1]
        return today.replace(day=last), END_HOUR, True
    m = re.fullmatch(rf"(?:(nächsten|kommenden) )?({'|'.join(_WEEKDAYS)})", phrase)
    if m is None:
        raise ValueError(phrase)
    ahead = (_WEEKDAYS.index(m[2]) - today.weekday()) % 7
    if m[1] and ahead == 0:
        ahead = 7
    # A plain weekday may be today when its hour is still ahead; see below.
    return today + timedelta(days=ahead), DEFAULT_HOUR, bool(m[1])


def resolve(expression: str, *, now: datetime, zone: ZoneInfo) -> datetime | None:
    """The moment (UTC) of `expression` at `now` in `zone`, or None if it cannot be read."""
    if now.tzinfo is None:
        raise ValueError("expected an aware clock")
    if len(expression) > MAX_LEN:
        return None
    text = _german(_normal(expression))
    if not text:
        return None
    if text.startswith("in "):
        return _relative(text, now, zone)
    local_now = now.astimezone(zone)
    today = local_now.date()
    iso = _ISO.fullmatch(text)
    if iso is not None:
        try:
            iso_day = date(int(iso[1]), int(iso[2]), int(iso[3]))
        except ValueError:
            return None
        hour, minute = (int(iso[4]), int(iso[5])) if iso[4] else (DEFAULT_HOUR, 0)
        return _local(iso_day, hour, minute, zone)
    text, named_day, dated = _take_date(text, today)
    if dated and named_day is None:
        return None
    text, clock, timed = _take_time(text)
    if timed and clock is None:
        return None
    words = text.split()
    parts = [w for w in words if w in _DAYPARTS]
    if len(parts) > 1:
        return None
    words = [w for w in words if w not in _DAYPARTS]
    day: date | None
    if dated:
        if [w for w in words if w != "am"]:
            return None
        day, default, explicit = named_day, DEFAULT_HOUR, True
    else:
        try:
            day, default, explicit = _day(words, today)
        except ValueError:
            return None
    if clock is not None:
        fitted = _fit(clock[0], parts[0] if parts else None)
        if fitted is None:
            return None
        hour, minute = fitted, clock[1]
    elif parts:
        hour, minute = _DAYPARTS[parts[0]], 0
    elif day is None:
        return None
    else:
        hour, minute = default, 0
    if day is None:
        # Only an hour: today while it is still ahead, otherwise tomorrow.
        moment = _local(today, hour, minute, zone)
        if moment is not None and moment <= now:
            moment = _local(today + timedelta(days=1), hour, minute, zone)
        return moment
    moment = _local(day, hour, minute, zone)
    if moment is not None and not explicit and moment <= now and day == today:
        # "Freitag" said on a Friday after the hour means the Friday ahead.
        moment = _local(day + timedelta(days=7), hour, minute, zone)
    return None if moment is None else moment.astimezone(UTC)
