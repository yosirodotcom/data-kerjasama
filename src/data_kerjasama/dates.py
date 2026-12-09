"""Indonesian date formatting helpers."""

from __future__ import annotations

from datetime import date

MONTHS_ID: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "Mei",
    "Jun",
    "Jul",
    "Agt",
    "Sep",
    "Okt",
    "Nov",
    "Des",
)


def format_date_id(value: date | str | None) -> str:
    """Format a date or ISO YYYY-MM-DD string as dd-MMM-YYYY in Indonesian."""
    if value is None or value == "":
        return ""
    parsed = date.fromisoformat(value) if isinstance(value, str) else value
    return f"{parsed.day:02d}-{MONTHS_ID[parsed.month - 1]}-{parsed.year}"
