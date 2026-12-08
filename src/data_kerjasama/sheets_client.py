"""Google Sheets v4 client wrapper."""

from __future__ import annotations

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from data_kerjasama.google_auth import get_credentials


class SheetsClient:
    """Thin client for reading tabular data from Google Sheets."""

    def __init__(self, creds: Credentials | None = None) -> None:
        self._creds = creds or get_credentials()
        self._service = build("sheets", "v4", credentials=self._creds)

    def get_first_sheet_title(self, spreadsheet_id: str) -> str:
        """Return the title of the first worksheet tab in a spreadsheet."""
        meta = (
            self._service.spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets.properties.title")
            .execute()
        )
        sheets = meta.get("sheets", [])
        if not sheets:
            raise ValueError(f"Spreadsheet {spreadsheet_id} has no sheets.")
        return sheets[0]["properties"]["title"]

    def read_table(
        self, spreadsheet_id: str, sheet_name: str | None = None
    ) -> tuple[list[str], list[list[str]]]:
        """Read header row and normalized string rows from a worksheet."""
        title = sheet_name or self.get_first_sheet_title(spreadsheet_id)
        escaped = title.replace("'", "''")
        result = (
            self._service.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=f"'{escaped}'",
                valueRenderOption="FORMATTED_VALUE",
            )
            .execute()
        )
        values: list[list[str]] = result.get("values", [])
        if not values:
            return [], []

        raw_headers = [str(cell).strip() for cell in values[0]]
        while raw_headers and raw_headers[-1] == "":
            raw_headers.pop()
        if not raw_headers:
            return [], []

        width = len(raw_headers)
        rows: list[list[str]] = []
        for raw_row in values[1:]:
            padded = [str(raw_row[i]) if i < len(raw_row) else "" for i in range(width)]
            if any(cell != "" for cell in padded):
                rows.append(padded)
        return raw_headers, rows
