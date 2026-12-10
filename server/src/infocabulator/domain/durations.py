"""Parsing of the duration / offset notations we meet in the wild."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

_ISO8601 = re.compile(
    r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$"
)
_HMS = re.compile(r"^(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?(?:(?P<s>\d+)s?)?$")


def parse_iso8601_duration(value: str | None) -> int | None:
    """``PT1H2M3S`` → 3723. ``P0D`` (live/upcoming) and garbage → None."""
    if not value or not (m := _ISO8601.match(value)):
        return None
    total = (
        int(m["d"] or 0) * 86400
        + int(m["h"] or 0) * 3600
        + int(m["m"] or 0) * 60
        + int(float(m["s"] or 0))
    )
    return total or None


def parse_offset(value: str | None) -> int | None:
    """YouTube ``t``/``start`` values: ``90``, ``90s``, ``1m30s``, ``1h2m3s`` → seconds."""
    if not value or not (m := _HMS.match(value.strip().lower())) or not any(m.groups()):
        return None
    return int(m["h"] or 0) * 3600 + int(m["m"] or 0) * 60 + int(m["s"] or 0) or None


def start_offset(url: str) -> int | None:
    """Start position encoded in a URL (``?t=``, ``&start=``, or ``#t=``)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    params = dict(parse_qsl(parts.query))
    params.update(parse_qsl(parts.fragment))
    return parse_offset(params.get("t") or params.get("start"))
