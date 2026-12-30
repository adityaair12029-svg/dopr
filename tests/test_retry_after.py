"""Offline checks for both forms of the HTTP Retry-After header."""

import pytest

from freefall.providers import base


@pytest.mark.parametrize(
    "value, expected",
    [
        ("Fri, 31 Dec 1999 23:59:59 GMT", 3.0),
        ("Friday, 31-Dec-99 23:59:59 GMT", 3.0),
        ("Fri Dec 31 23:59:59 1999", 3.0),
        ("Fri, 31 Dec 1999 23:59:55 GMT", None),
        ("Fri, 31 Dec 1999 23:59:56 GMT", None),
        ("Sat, 01 Jan 2000 00:00:56 GMT", 60.0),
        ("Fri, 99 Dec 1999 23:59:59 GMT", None),
        ("not a date", None),
        ("0", 0.0),
        ("7", 7.0),
        (" 1.5 ", 1.5),
        ("-1", None),
        ("nan", None),
        ("inf", None),
        (None, None),
    ],
)
def test_retry_after_formats(monkeypatch, value, expected):
    monkeypatch.setattr(base.time, "time", lambda: 946684796.0)
    assert base.parse_retry_after(value) == expected


@pytest.mark.parametrize(
    "value, wait",
    [
        ("Fri, 31 Dec 1999 23:59:59 GMT", 3.0),
        ("Sat, 01 Jan 2000 00:00:56 GMT", base.BLIP_MAX_WAIT_S),
        ("Fri, 31 Dec 1999 23:59:55 GMT", base.BLIP_WAIT_S),
    ],
)
def test_the_retry_waits_for_a_date_ahead_and_the_default_for_a_past_one(monkeypatch, value, wait):
    monkeypatch.setattr(base.time, "time", lambda: 946684796.0)
    exc = base.ProviderError("HTTP 503 from x", status=503, retry_after=base.parse_retry_after(value))
    assert base.blip_delay(exc) == wait
