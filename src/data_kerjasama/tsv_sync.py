"""Sync Google Sheets tables into local TSV files using Polars."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import polars as pl

from data_kerjasama.config import DATA_DIR, SHEETS_FOLDER_ID
from data_kerjasama.drive_client import DriveClient
from data_kerjasama.google_auth import get_credentials
from data_kerjasama.schema import DATE_COLUMNS, SCHEMA_COLUMNS, TABLES
from data_kerjasama.sheets_client import SheetsClient

_SYNC_STATE_FILENAME = ".sync_state.json"


def discover_table_spreadsheets(
    drive: DriveClient, folder_id: str
) -> dict[str, dict[str, str]]:
    """Find spreadsheet IDs and modifiedTime in folder_id for canonical tables."""
    files = drive.list_files(
        folder_id=folder_id,
        page_size=100,
        query="mimeType = 'application/vnd.google-apps.spreadsheet'",
    )
    return {
        item["name"]: {
            "id": item["id"],
            "modifiedTime": item.get("modifiedTime", ""),
        }
        for item in files
        if item.get("name") in SCHEMA_COLUMNS
    }


def _load_sync_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_sync_state(path: Path, state: dict[str, Any]) -> None:
    path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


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
    force: bool = False,
) -> list[dict[str, Any]]:
    """Download schema tables from Google Sheets to local TSVs incrementally."""
    target_folder = folder_id or SHEETS_FOLDER_ID
    if not target_folder:
        raise ValueError(
            "Missing folder_id. Set GOOGLE_SHEETS_FOLDER_ID in .env or pass --folder-id."
        )

    out_dir = data_dir or DATA_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / _SYNC_STATE_FILENAME
    state = _load_sync_state(state_path)

    creds = get_credentials()
    drive = DriveClient(creds)
    sheets = SheetsClient(creds)
    sheet_map = discover_table_spreadsheets(drive, target_folder)

    summaries: list[dict[str, Any]] = []
    for table_name in TABLES:
        info = sheet_map.get(table_name)
        if not info:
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

        spreadsheet_id = info["id"]
        modified_time = info["modifiedTime"]
        out_path = out_dir / f"{table_name}.tsv"
        prev = state.get(table_name, {})

        if (
            not force
            and out_path.exists()
            and modified_time
            and prev.get("modifiedTime") == modified_time
        ):
            summaries.append(
                {
                    "table": table_name,
                    "status": "SKIPPED",
                    "rows": prev.get("rows", 0),
                    "path": out_path,
                    "missing_cols": [],
                    "extra_cols": [],
                }
            )
            continue

        headers, rows = sheets.read_table(
            spreadsheet_id,
            date_columns=DATE_COLUMNS.get(table_name, ()),
        )
        df = _build_string_dataframe(headers, rows)
        df.write_csv(out_path, separator="\t")

        expected = SCHEMA_COLUMNS[table_name]
        missing_cols = [col for col in expected if col not in headers]
        extra_cols = [col for col in headers if col not in expected]

        state[table_name] = {
            "id": spreadsheet_id,
            "modifiedTime": modified_time,
            "rows": df.height,
        }
        summaries.append(
            {
                "table": table_name,
                "status": "UPDATED",
                "rows": df.height,
                "path": out_path,
                "missing_cols": missing_cols,
                "extra_cols": extra_cols,
            }
        )

    _save_sync_state(state_path, state)
    return summaries
