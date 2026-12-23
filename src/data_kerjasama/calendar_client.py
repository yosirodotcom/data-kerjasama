"""Google Calendar v3 API client."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from googleapiclient.discovery import build

from data_kerjasama.google_auth import get_credentials

CALENDAR_PEJABAT_OFF_DUTY = "Jadwal Pejabat Off Duty"
DEFAULT_TIMEZONE = "Asia/Pontianak"


class CalendarClient:
    """Thin wrapper around the Google Calendar v3 API."""

    def __init__(self) -> None:
        creds = get_credentials()
        self._service = build("calendar", "v3", credentials=creds)

    def list_calendars(self) -> list[dict[str, Any]]:
        """Return all calendars accessible to the authenticated user."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            resp = (
                self._service.calendarList()
                .list(maxResults=100, pageToken=page_token)
                .execute()
            )
            items.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def get_calendar_by_summary(self, summary: str) -> dict[str, Any] | None:
        """Find a calendar by summary/name (case-insensitive)."""
        target = summary.strip().casefold()
        for cal in self.list_calendars():
            if cal.get("summary", "").strip().casefold() == target:
                return cal
        return None

    def get_or_create_calendar(
        self,
        summary: str = CALENDAR_PEJABAT_OFF_DUTY,
        time_zone: str = DEFAULT_TIMEZONE,
    ) -> dict[str, Any]:
        """Return an existing calendar by summary, or create a secondary calendar."""
        existing = self.get_calendar_by_summary(summary)
        if existing:
            return existing
        return (
            self._service.calendars()
            .insert(body={"summary": summary.strip(), "timeZone": time_zone})
            .execute()
        )

    def list_events(
        self,
        calendar_id: str,
        time_min: str | None = None,
        max_results: int = 50,
    ) -> list[dict[str, Any]]:
        """List events from a calendar sorted by start time."""
        kwargs: dict[str, Any] = {
            "calendarId": calendar_id,
            "singleEvents": True,
            "orderBy": "startTime",
            "maxResults": max_results,
        }
        if time_min:
            if "T" in time_min:
                kwargs["timeMin"] = time_min
            else:
                kwargs["timeMin"] = f"{time_min}T00:00:00+07:00"
        resp = self._service.events().list(**kwargs).execute()
        return resp.get("items", [])

    def add_all_day_event(
        self,
        calendar_id: str,
        summary: str,
        start_date: str,
        end_date: str | None = None,
        description: str = "",
    ) -> dict[str, Any]:
        """Create an all-day event (end_date is inclusive and converted to exclusive)."""
        start_d = date.fromisoformat(start_date.strip())
        end_d = date.fromisoformat(end_date.strip()) if end_date else start_d
        exclusive_end = (end_d + timedelta(days=1)).isoformat()

        body: dict[str, Any] = {
            "summary": summary.strip(),
            "start": {"date": start_d.isoformat()},
            "end": {"date": exclusive_end},
        }
        if description:
            body["description"] = description
        return self._service.events().insert(calendarId=calendar_id, body=body).execute()

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        """Delete an event from a calendar."""
        self._service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
