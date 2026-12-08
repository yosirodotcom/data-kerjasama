"""Sync Google Sheets tables into local TSV files using Polars."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from data_kerjasama.config import DATA_DIR, SHEETS_FOLDER_ID
from data_kerjasama.drive_client import DriveClient
from data_kerjasama.google_auth import get_credentials
from data_kerjasama.schema import SCHEMA_COLUMNS, TABLES
from data_kerjasama.sheets_client import SheetsClient


def discover_table_spreadsheets(drive: DriveClient, folder_id: str) -> dict[str, str]:
    """Find spreadsheet IDs in folder_id matching the 16 canonical schema tables."""
    files = drive.list_files(
        folder_id=folder_id,
        page_size=100,
        query="mimeType = 'application/vnd.google-apps.spreadsheet'",
    )
    return {
        item["name"]: item["id"]
        for item in files
        if item.get("name") in SCHEMA_COLUMNS
    }


def _build_string_dataframe(headers: list[str], rows: list[list[str]]) -> pl.DataFrame:
    """Build a Polars DataFrame where every column has pl.String dtype."""
    columns = {
        col: pl.Series(col, [row[idx] for row in rows], dtype=pl.String)
        for idx, col in enumerate(headers)
    }
    return pl.DataFrame(columns)


def pull_all_tables(
    folder_id: str | None = None,
    data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Download all 16 schema tables from Google Sheets to local TSV files."""
    target_folder = folder_id or SHEETS_FOLDER_ID
    if not target_folder:
        raise ValueError(
            "Missing folder_id. Set GOOGLE_SHEETS_FOLDER_ID in .env or pass --folder-id."
        )

    out_dir = data_dir or DATA_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    creds = get_credentials()
    drive = DriveClient(creds)
    sheets = SheetsClient(creds)
    sheet_map = discover_table_spreadsheets(drive, target_folder)

    summaries: list[dict[str, Any]] = []
    for table_name in TABLES:
        spreadsheet_id = sheet_map.get(table_name)
        if not spreadsheet_id:
            summaries.append(
                {
                    "table": table_name,
                    "status": "MISSING_SHEET",
                    "rows": 0,
                    "path": None,
                    "missing_cols": [],
                    "extra_cols": [],
                }
            )
            continue

        headers, rows = sheets.read_table(spreadsheet_id)
        df = _build_string_dataframe(headers, rows)
        out_path = out_dir / f"{table_name}.tsv"
        df.write_csv(out_path, separator="\t")

        expected = SCHEMA_COLUMNS[table_name]
        missing_cols = [col for col in expected if col not in headers]
        extra_cols = [col for col in headers if col not in expected]
        summaries.append(
            {
                "table": table_name,
                "status": "OK",
                "rows": df.height,
                "path": out_path,
                "missing_cols": missing_cols,
                "extra_cols": extra_cols,
            }
        )

    return summaries
