"""Output check before every send, without a model (SE-13).

1. Every source used lies in the room profile.
2. The data class of the case does not exceed the channel's ceiling.
3. No address or reference that does not come from an allowed source or the
   allow list: links in any notation, images, mail addresses and bare host
   names in any script and IP addresses (clients turn them into links; a
   subdomain can carry data). Common file names such as `bericht.pdf` stay.
   The text is normalised first (NFKC, dot lookalikes, invisible characters).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from app.core.content import DataClass

REMOVED_MARK = "[…]"

# Labels in any script (clients link international names too), underscores
# inside a label, and punycode top-level domains.
_LABEL = r"[^\W_](?:[\w-]*[^\W_])?"
_HOST = r"(?:" + _LABEL + r"\.)+(?:xn--[a-z0-9-]{1,59}|[^\W\d_]{2,63})"
_IP = r"\d{1,3}(?:\.\d{1,3}){3}"
_URL = re.compile(
    r"(?:(?:h[tx]{2}ps?|ftp)://|(?<![\w:/])//|\bwww\.)" + r"[^\s<>\"'()\[\]]+"
    r"|\b(?:" + _HOST + "|" + _IP + r"(?::\d+)?)/[^\s<>\"'()\[\]]*",
    re.IGNORECASE,
)
_MAIL = re.compile(r"\b[\w.%+-]+@" + _HOST + r"\b", re.IGNORECASE)
_BARE_IP = re.compile(r"(?<![\w.])" + _IP + r"(?::\d+)?(?!\.?\w)")
# Characters a client reads as a dot in a host name, and invisible characters
# that could split a name so that a pattern no longer sees it.
_DOTS = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_DOTS)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


_MD_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]*)\)")
_HTML_IMG = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_BARE_HOST = re.compile(r"(?<![\w@/.-])" + _HOST + r"(?![\w/@-])", re.IGNORECASE)
_FILE_ENDINGS = frozenset(
    [
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "odt",
        "ods",
        "odp",
        "txt",
        "csv",
        "md",
        "rtf",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "svg",
        "zip",
        "ics",
        "eml",
        "msg",
        "xml",
        "json",
        "yaml",
        "yml",
        "html",
        "htm",
        "py",
        "log",
    ]
)


@dataclass(frozen=True)
class OutputVerdict:
    send: bool
    text: str
    removed: tuple[str, ...]
    code: str


def _host_of(url: str) -> str:
    rest = re.sub(r"^(?:[a-z]+:)?//", "", url, flags=re.IGNORECASE)
    return rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0].lower()


def _allowed(host: str, allowed_hosts: Iterable[str]) -> bool:
    return any(host == h or host.endswith("." + h) for h in allowed_hosts)


def check_output(
    text: str,
    *,
    sources_used: Iterable[str],
    room_sources: frozenset[str],
    case_class: DataClass,
    channel_ceiling: DataClass,
    allowed_hosts: Iterable[str],
    allowed_addresses: frozenset[str],
) -> OutputVerdict:
    if any(s not in room_sources for s in sources_used):
        return OutputVerdict(False, "", (), "ASSIST-OUTPUT-SOURCE-OUTSIDE-PROFILE")
    if case_class > channel_ceiling:
        return OutputVerdict(False, "", (), "ASSIST-OUTPUT-DATA-CLASS")

    text = _normalize(text)
    hosts = tuple(h.lower() for h in allowed_hosts)
    removed: list[str] = []

    def drop(found: str) -> str:
        removed.append(found)
        return REMOVED_MARK

    # Images are never sent: a client would fetch them without a click.
    text = _HTML_IMG.sub(lambda m: drop(m.group(0)), text)
    text = _MD_IMAGE.sub(lambda m: drop(m.group(1)), text)

    def url(m: re.Match[str]) -> str:
        found = m.group(0).rstrip(".,;:!?")
        tail = m.group(0)[len(found) :]
        if found.lower().startswith(("http://", "https://")) and _allowed(_host_of(found), hosts):
            return m.group(0)
        return drop(found) + tail

    text = _MAIL.sub(
        lambda m: m.group(0) if m.group(0).lower() in allowed_addresses else drop(m.group(0)), text
    )
    text = _URL.sub(url, text)

    def bare(m: re.Match[str]) -> str:
        found = m.group(0).rstrip(".")
        tail = m.group(0)[len(found) :]
        host = found.lower()
        # `bericht.pdf` stays; `daten.attacker.zip` is a host (.zip is a real TLD).
        file_name = host.count(".") == 1 and host.rsplit(".", 1)[-1] in _FILE_ENDINGS
        if _allowed(host, hosts) or file_name:
            return m.group(0)
        return drop(found) + tail

    text = _BARE_HOST.sub(bare, text)
    text = _BARE_IP.sub(lambda m: drop(m.group(0)), text)
    code = "ASSIST-OUTPUT-REFERENCE-REMOVED" if removed else "ASSIST-OUTPUT-OK"
    return OutputVerdict(True, text, tuple(removed), code)
