"""Google Sheets v4 client wrapper."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Sequence

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from data_kerjasama.google_auth import get_credentials

_SHEETS_EPOCH = date(1899, 12, 30)


def _serial_to_iso_date(value: Any) -> str | None:
    """Convert a Google Sheets serial date number to ISO YYYY-MM-DD."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (_SHEETS_EPOCH + timedelta(days=int(value))).isoformat()
    return None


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
        self,
        spreadsheet_id: str,
        sheet_name: str | None = None,
        date_columns: Sequence[str] = (),
    ) -> tuple[list[str], list[list[str]]]:
        """Read header row and normalized string rows from a worksheet."""
        title = sheet_name or self.get_first_sheet_title(spreadsheet_id)
        escaped = title.replace("'", "''")
        range_ref = f"'{escaped}'"

        formatted = (
            self._service.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=range_ref,
                valueRenderOption="FORMATTED_VALUE",
            )
            .execute()
        )
        values: list[list[Any]] = formatted.get("values", [])
        if not values:
            return [], []

        raw_headers = [str(cell).strip() for cell in values[0]]
        while raw_headers and raw_headers[-1] == "":
            raw_headers.pop()
        if not raw_headers:
            return [], []

        date_col_set = set(date_columns)
        date_col_indices = [
            idx for idx, col in enumerate(raw_headers) if col in date_col_set
        ]

        unformatted_values: list[list[Any]] = []
        if date_col_indices:
            unformatted = (
                self._service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=spreadsheet_id,
                    range=range_ref,
                    valueRenderOption="UNFORMATTED_VALUE",
                    dateTimeRenderOption="SERIAL_NUMBER",
                )
                .execute()
            )
            unformatted_values = unformatted.get("values", [])

        width = len(raw_headers)
        rows: list[list[str]] = []
        for row_idx, raw_row in enumerate(values[1:], start=1):
            padded = [str(raw_row[i]) if i < len(raw_row) else "" for i in range(width)]
            if not any(cell != "" for cell in padded):
                continue

            if date_col_indices and row_idx < len(unformatted_values):
                raw_unfmt = unformatted_values[row_idx]
                for col_idx in date_col_indices:
                    if col_idx < len(raw_unfmt):
                        iso = _serial_to_iso_date(raw_unfmt[col_idx])
                        if iso is not None:
                            padded[col_idx] = iso

            rows.append(padded)
        return raw_headers, rows

    def append_rows(
        self,
        spreadsheet_id: str,
        rows: list[list[Any]],
        sheet_name: str | None = None,
    ) -> dict[str, Any]:
        """Append rows to a worksheet using USER_ENTERED formatting."""
        title = sheet_name or self.get_first_sheet_title(spreadsheet_id)
        escaped = title.replace("'", "''")
        return (
            self._service.spreadsheets()
            .values()
            .append(
                spreadsheetId=spreadsheet_id,
                range=f"'{escaped}'!A1",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": rows},
            )
            .execute()
        )

    def update_row_by_id(
        self,
        spreadsheet_id: str,
        row_id: str,
        row_values: list[Any],
        sheet_name: str | None = None,
    ) -> bool:
        """Find the row matching row_id in the 'id' column and update it in place."""
        title = sheet_name or self.get_first_sheet_title(spreadsheet_id)
        escaped = title.replace("'", "''")
        formatted = (
            self._service.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=f"'{escaped}'",
                valueRenderOption="FORMATTED_VALUE",
            )
            .execute()
        )
        values: list[list[Any]] = formatted.get("values", [])
        if not values:
            return False

        raw_headers = [str(cell).strip() for cell in values[0]]
        while raw_headers and raw_headers[-1] == "":
            raw_headers.pop()
        if "id" not in raw_headers:
            raise ValueError(f"Spreadsheet {spreadsheet_id} has no 'id' column.")
        id_col_idx = raw_headers.index("id")
        target_id = row_id.strip()

        target_row_num: int | None = None
        for idx, raw_row in enumerate(values[1:], start=2):
            if id_col_idx < len(raw_row) and str(raw_row[id_col_idx]).strip() == target_id:
                target_row_num = idx
                break

        if target_row_num is None:
            return False

        (
            self._service.spreadsheets()
            .values()
            .update(
                spreadsheetId=spreadsheet_id,
                range=f"'{escaped}'!A{target_row_num}",
                valueInputOption="USER_ENTERED",
                body={"values": [row_values]},
            )
            .execute()
        )
        return True
