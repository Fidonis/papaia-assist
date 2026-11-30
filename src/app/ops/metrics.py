"""Metrics of the module without reference to persons (OP-07).

Four kinds only: backlog, response times, refused actions by reason code and
model errors by reason code. The only label is a reason code of the module
(`ASSIST-...`); a person, room, sender or text cannot become a label, because
anything else is refused. Nothing is sent anywhere: Prometheus of the
platform reads the text form with a token (SE-56).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

CODE = re.compile(r"ASSIST-[A-Z]+(?:-[A-Z]+)*")
BUCKETS = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0)


class MetricsError(ValueError):
    code = "ASSIST-METRICS-LABEL"


def _code(code: str) -> str:
    if not CODE.fullmatch(code):
        raise MetricsError("label is not a reason code")
    return code


@dataclass
class Metrics:
    _refused: Counter[str] = field(default_factory=Counter)
    _model: Counter[str] = field(default_factory=Counter)
    _times: list[float] = field(default_factory=list)

    def refused(self, code: str) -> None:
        self._refused[_code(code)] += 1

    def model_error(self, code: str) -> None:
        self._model[_code(code)] += 1

    def answered(self, seconds: float) -> None:
        self._times.append(float(seconds))

    def render(self, *, backlog: int) -> str:
        out = ["# TYPE assist_backlog gauge", f"assist_backlog {int(backlog)}"]
        out.append("# TYPE assist_refused_total counter")
        out += [f'assist_refused_total{{code="{c}"}} {n}' for c, n in sorted(self._refused.items())]
        out.append("# TYPE assist_model_errors_total counter")
        out += [
            f'assist_model_errors_total{{code="{c}"}} {n}' for c, n in sorted(self._model.items())
        ]
        out.append("# TYPE assist_response_seconds histogram")
        for b in BUCKETS:
            n = sum(1 for t in self._times if t <= b)
            out.append(f'assist_response_seconds_bucket{{le="{b:g}"}} {n}')
        out.append(f'assist_response_seconds_bucket{{le="+Inf"}} {len(self._times)}')
        out.append(f"assist_response_seconds_sum {sum(self._times):g}")
        out.append(f"assist_response_seconds_count {len(self._times)}")
        return "\n".join(out) + "\n"
