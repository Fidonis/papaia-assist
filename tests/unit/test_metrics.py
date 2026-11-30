"""Metrics without reference to persons; the endpoint needs a token (OP-07, SE-56)."""

from __future__ import annotations

import pytest
from api.asgi import Client

from app.ops.metrics import Metrics, MetricsError
from app.services import main as entry


class _Inbox:
    async def put(self, event: dict[str, object]) -> bool:
        return True

    async def backlog(self) -> int:
        return 3


@pytest.mark.req("OP-07")
@pytest.mark.sector("E-22")
def test_only_the_four_kinds_with_a_reason_code() -> None:
    m = Metrics()
    m.refused("ASSIST-GATE-AUDIENCE")
    m.refused("ASSIST-GATE-AUDIENCE")
    m.model_error("ASSIST-READER-SCHEMA")
    m.answered(0.4)
    m.answered(7.0)
    text = m.render(backlog=3)
    assert 'assist_refused_total{code="ASSIST-GATE-AUDIENCE"} 2' in text
    assert 'assist_model_errors_total{code="ASSIST-READER-SCHEMA"} 1' in text
    assert "assist_backlog 3" in text
    assert 'assist_response_seconds_bucket{le="1"} 1' in text
    assert 'assist_response_seconds_bucket{le="+Inf"} 2' in text
    assert "assist_response_seconds_count 2" in text


@pytest.mark.req("OP-07")
@pytest.mark.parametrize(
    "code", ["anna@example.org", "ASSIST-GATE-AUDIENCE anna", "!room:example.org", "", "u-17"]
)
def test_anything_but_a_reason_code_is_refused(code: str) -> None:
    m = Metrics()
    with pytest.raises(MetricsError):
        m.refused(code)
    with pytest.raises(MetricsError):
        m.model_error(code)


@pytest.mark.req("OP-07", "SE-56")
def test_metrics_endpoint_needs_its_token() -> None:
    m = Metrics()
    m.refused("ASSIST-GATE-AUDIENCE")
    c = Client(
        entry.core_app(_Inbox(), secrets={"s": "whsec_eA=="}, metrics=m, metrics_token="t" * 32)
    )
    assert c.get("/metrics").status_code == 401  # noqa: PLR2004
    assert c.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401  # noqa: PLR2004
    r = c.get("/metrics", headers={"Authorization": "Bearer " + "t" * 32})
    assert r.status_code == 200 and "assist_backlog 3" in r.text  # noqa: PLR2004
    off = Client(entry.core_app(_Inbox(), secrets={"s": "whsec_eA=="}))
    assert off.get("/metrics").status_code == 404  # noqa: PLR2004
