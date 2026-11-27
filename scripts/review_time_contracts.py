"""Strict time parsing for bounded historical diagnostics."""
from datetime import datetime, timezone


def utc_epoch_seconds(value: str) -> float:
    """Convert an explicit-offset ISO timestamp to UTC epoch seconds."""
    if not isinstance(value, str):
        raise ValueError("Time must be an ISO timestamp with an explicit UTC offset")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Naive time is not admissible; source time scale must be explicit")
    return parsed.astimezone(timezone.utc).timestamp()
