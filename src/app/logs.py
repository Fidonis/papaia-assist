"""The log of a service: one setup for every entry point.

Python drops every line below WARNING of a logger nobody configured, and uvicorn
configures only its own loggers. Each process therefore sets up its log before it
starts anything:

- `papaia.audit`: one JSON object per line on standard output, nothing else in the
  line, whatever level uvicorn runs with, and never twice.
- the module's own loggers (`assist.*`, `papaia.assist.*`, `app.*`): from INFO on
  standard error, with level and name.
- every other library: from WARNING, as before. The HTTP client names whole
  addresses at INFO; they stay out.

A one-shot step whose standard output is its result (the module actions of a
restore, a key set) writes the audit lines to standard error too.
"""

from __future__ import annotations

import logging
import sys

AUDIT = "papaia.audit"
OWN = ("assist", "papaia.assist", "app")
_NAME = "assist-log"
_AUDIT_NAME = "assist-audit-log"


def _handler(logger: logging.Logger, name: str) -> logging.Handler | None:
    """A new handler for `logger`, or None when an earlier setup added it."""
    if any(h.get_name() == name for h in logger.handlers):
        return None
    handler = logging.StreamHandler()
    handler.set_name(name)
    logger.addHandler(handler)
    return handler


def setup(*, audit_to_stdout: bool = True) -> None:
    """Set up the log of this process; a second call changes nothing."""
    root = logging.getLogger()
    if (handler := _handler(root, _NAME)) is not None:
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    for name in OWN:
        logging.getLogger(name).setLevel(logging.INFO)
    audit = logging.getLogger(AUDIT)
    audit.setLevel(logging.INFO)
    audit.propagate = False
    if (handler := _handler(audit, _AUDIT_NAME)) is not None:
        handler.setFormatter(logging.Formatter("%(message)s"))
        if audit_to_stdout and isinstance(handler, logging.StreamHandler):
            handler.setStream(sys.stdout)
