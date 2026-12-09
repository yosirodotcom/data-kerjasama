"""Parse, validate, and apply human-editable Markdown staging files."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from data_kerjasama.checks import get_categorical_values, load_tsv
from data_kerjasama.config import (
    DATA_DIR,
    DRIVE_DOCS_2026_SCANS_FOLDER_ID,
    SHEETS_FOLDER_ID,
)
from data_kerjasama.drive_client import DriveClient
from data_kerjasama.firestore_sync import push_all_tables
from data_kerjasama.google_auth import get_credentials
from data_kerjasama.schema import DATE_COLUMNS, SCHEMA_COLUMNS, TABLES
from data_kerjasama.sheets_client import SheetsClient
from data_kerjasama.tsv_sync import discover_table_spreadsheets, pull_all_tables

_VALID_ACTIONS = frozenset({"INSERT", "UPDATE", "REUSE"})
_PENDING_UPLOAD_SENTINEL = "PENDING_UPLOAD"

_FOREIGN_KEYS: dict[tuple[str, str], str] = {
    ("T_mitra", "kategori_mitra"): "N_kategori_mitra",
    ("M_afiliasi_person", "ref_person"): "T_person",
    ("M_afiliasi_person", "ref_mitra"): "T_mitra",
    ("M_afiliasi_person", "ref_unit_polnep"): "N_unit",
    ("T_pengajuan_kerjasama", "ref_unit_polnep"): "N_unit",
    ("T_pengajuan_kerjasama", "ref_inisiator"): "M_afiliasi_person",
    ("T_dokumen_kerjasama", "ref_pengajuan_kerjasama"): "T_pengajuan_kerjasama",
    ("T_dokumen_kerjasama", "ref_dokumen_induk"): "T_dokumen_kerjasama",
    ("T_dokumen_kerjasama", "ref_penandatangan"): "M_afiliasi_person",
    ("T_kegiatan", "ref_pic"): "M_afiliasi_person",
    ("T_kegiatan", "ref_ruang_lingkup"): "N_ruang_lingkup",
    ("T_output", "ref_kegiatan"): "T_kegiatan",
    ("M_ruang_lingkup", "ref_dokumen_kerjasama"): "T_dokumen_kerjasama",
    ("M_ruang_lingkup", "ref_ruang_lingkup"): "N_ruang_lingkup",
    ("M_mitra_bekerjasama", "ref_pengajuan_kerjasama"): "T_pengajuan_kerjasama",
    ("M_mitra_bekerjasama", "ref_mitra"): "T_mitra",
    ("M_mitra_bekerjasama", "ref_pic_mitra"): "M_afiliasi_person",
    ("M_mitra_bekerjasama", "ref_penandatangan_mitra"): "M_afiliasi_person",
    ("M_IKU", "ref_kegiatan"): "T_kegiatan",
    ("M_IKU", "ref_IKU"): "N_IKU",
    ("M_kegiatan", "ref_dokumen_kerjasama"): "T_dokumen_kerjasama",
    ("M_kegiatan", "ref_kegiatan"): "T_kegiatan",
    ("M_unit_pelaksana", "ref_kegiatan"): "T_kegiatan",
    ("M_unit_pelaksana", "ref_person"): "T_person",
    ("M_unit_pelaksana", "ref_unit"): "N_unit",
}

_STRICT_ENUMS: dict[tuple[str, str], frozenset[str]] = {
    ("T_pengajuan_kerjasama", "status_pengajuan"): frozenset(
        {"DISCONTINUED", "FINISHED", "ON PROCESS", "STAGNAN"}
    ),
    ("T_pengajuan_kerjasama", "sifat_pengajuan"): frozenset(
        {"ADDENDUM", "BARU", "PERPANJANGAN"}
    ),
    ("T_pengajuan_kerjasama", "jenis_dokumen"): frozenset(
        {"KONTRAK", "MOU", "PKS", "PSM", "RENCANA IMPLEMENTASI"}
    ),
    ("T_pengajuan_kerjasama", "satuan_durasi_perjanjian"): frozenset(
        {"BULAN", "HARI", "OPEN", "TAHUN"}
    ),
    ("T_pengajuan_kerjasama", "inisiasi"): frozenset(
        {"JURUSAN/PRODI", "K/L", "MITRA", "POLNEP"}
    ),
    ("T_dokumen_kerjasama", "status_laporkerma"): frozenset(
        {"BELUM", "SUDAH", "TIDAK PERLU"}
    ),
    ("T_dokumen_kerjasama", "kelengkapan_data"): frozenset({"FALSE", "TRUE"}),
    ("T_kegiatan", "wilayah_kerjasama"): frozenset(
        {"INTERNASIONAL", "LOKAL", "NASIONAL"}
    ),
    ("M_afiliasi_person", "jenis_afiliasi"): frozenset(
        {"Internal Polnep", "Mitra Eksternal"}
    ),
    ("M_afiliasi_person", "status_aktif"): frozenset({"FALSE", "TRUE"}),
    ("M_unit_pelaksana", "status"): frozenset(
        {"Alumni", "Dosen", "Mahasiswa", "Teknisi", "Tendik"}
    ),
}

_EXTENSIBLE_ENUMS: tuple[tuple[str, str], ...] = (
    ("T_mitra", "sub_kategori_mitra"),
    ("T_person", "salutation"),
    ("T_kegiatan", "sub_kategori"),
)

_META_LINE_RE = re.compile(
    r"^\s*-\s+(?:\*\*)?(upload_local_path|upload_folder_id|upload_filename)(?:\*\*)?\s*:\s*(.*)$"
)
_HEADING_RE = re.compile(r"^##\s+(\S+)\s*$")
_SEP_CELL_RE = re.compile(r"^:?-{2,}:?$")


def _split_md_row(line: str) -> list[str]:
    """Split a GitHub-Flavored Markdown pipe row into unescaped stripped cells."""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith(r"\|"):
        text = text[:-1]

    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text) and text[i + 1] == "|":
            buf.append("|")
            i += 2
        elif ch == "|":
            cells.append("".join(buf).strip())
            buf.clear()
            i += 1
        else:
            buf.append(ch)
            i += 1
    cells.append("".join(buf).strip())
    return cells


def _is_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(_SEP_CELL_RE.match(c) for c in cells)


def parse_staging_markdown(
    md_path: Path,
) -> tuple[dict[str, str], dict[str, list[dict[str, str]]]]:
    """Parse upload metadata and schema tables from a staging Markdown file."""
    if not md_path.is_file():
        raise FileNotFoundError(f"Staging markdown file not found: {md_path}")

    metadata: dict[str, str] = {}
    tables: dict[str, list[dict[str, str]]] = {}

    current_table: str | None = None
    headers: list[str] | None = None

    for raw_line in md_path.read_text(encoding="utf-8").splitlines():
        meta_match = _META_LINE_RE.match(raw_line)
        if meta_match:
            metadata[meta_match.group(1)] = meta_match.group(2).strip().strip("`")
            continue

        heading_match = _HEADING_RE.match(raw_line.strip())
        if heading_match:
            section = heading_match.group(1)
            current_table = section if section in SCHEMA_COLUMNS else None
            headers = None
            continue

        if current_table is None:
            continue

        stripped = raw_line.strip()
        if not stripped.startswith("|"):
            if headers is not None and stripped == "":
                continue
            continue

        cells = _split_md_row(stripped)
        if headers is None:
            headers = cells
            tables.setdefault(current_table, [])
            continue

        if _is_separator_row(cells):
            continue

        if len(cells) != len(headers):
            raise ValueError(
                f"Table {current_table}: row has {len(cells)} cells, expected {len(headers)}: {raw_line}"
            )
        row_dict = {col: val for col, val in zip(headers, cells)}
        tables[current_table].append(row_dict)

    return metadata, tables


def _is_valid_iso_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def validate_staging(
    md_path: Path, data_dir: Path | None = None
) -> dict[str, list[str]]:
    """Validate staging Markdown against local TSVs, FKs, dates, and enums."""
    base_dir = data_dir or DATA_DIR
    metadata, tables = parse_staging_markdown(md_path)
    errors: list[str] = []
    warnings: list[str] = []

    if not tables:
        errors.append("No schema tables found in staging file.")
        return {"errors": errors, "warnings": warnings}

    existing_ids: dict[str, set[str]] = {}
    for table in TABLES:
        df = load_tsv(table, base_dir)
        existing_ids[table] = {v for v in df["id"].to_list() if v}

    staged_ids: dict[str, set[str]] = {
        table: {row.get("id", "") for row in rows if row.get("id")}
        for table, rows in tables.items()
    }

    cats = get_categorical_values(base_dir)["enums"]
    needs_upload = False

    for table, rows in tables.items():
        expected_cols = set(SCHEMA_COLUMNS[table])
        date_cols = set(DATE_COLUMNS.get(table, ()))
        seen_ids: set[str] = set()

        for idx, row in enumerate(rows, start=1):
            label = f"{table}[row {idx}]"
            action = row.get("_action", "")
            if action not in _VALID_ACTIONS:
                errors.append(
                    f"{label}: invalid _action {action!r}; must be INSERT, UPDATE, or REUSE."
                )

            unknown_cols = [
                col for col in row if col != "_action" and col not in expected_cols
            ]
            if unknown_cols:
                errors.append(f"{label}: unknown column(s) {unknown_cols}.")

            row_id = row.get("id", "")
            if not row_id:
                errors.append(f"{label}: missing required 'id'.")
            else:
                if row_id in seen_ids:
                    errors.append(f"{label}: duplicate id {row_id!r} inside staging.")
                seen_ids.add(row_id)

                if action == "INSERT" and row_id in existing_ids[table]:
                    errors.append(
                        f"{label}: INSERT id {row_id!r} already exists in {table}.tsv."
                    )
                elif action in ("UPDATE", "REUSE") and row_id not in existing_ids[table]:
                    errors.append(
                        f"{label}: {action} id {row_id!r} not found in {table}.tsv."
                    )

            for col in date_cols:
                val = row.get(col, "")
                if val and not _is_valid_iso_date(val):
                    errors.append(
                        f"{label}.{col}: invalid ISO date {val!r} (expected YYYY-MM-DD)."
                    )

            if action == "REUSE":
                continue

            for (fk_table, fk_col), ref_table in _FOREIGN_KEYS.items():
                if fk_table != table:
                    continue
                val = row.get(fk_col, "")
                if not val:
                    continue
                allowed_ids = existing_ids[ref_table] | staged_ids.get(ref_table, set())
                if val not in allowed_ids:
                    errors.append(
                        f"{label}.{fk_col}: foreign key {val!r} not found in {ref_table}."
                    )

            for (enum_table, enum_col), valid_vals in _STRICT_ENUMS.items():
                if enum_table != table:
                    continue
                val = row.get(enum_col, "")
                if val and val not in valid_vals:
                    errors.append(
                        f"{label}.{enum_col}: invalid value {val!r}; allowed (case-sensitive): {sorted(valid_vals)}."
                    )

            for ext_table, ext_col in _EXTENSIBLE_ENUMS:
                if ext_table != table:
                    continue
                val = row.get(ext_col, "")
                known_vals = cats.get(ext_table, {}).get(ext_col, [])
                if val and known_vals and val not in known_vals:
                    warnings.append(
                        f"{label}.{ext_col}: value {val!r} is not in existing exact categories {known_vals}."
                    )

            if table == "T_dokumen_kerjasama" and row.get("link_dokumen") == _PENDING_UPLOAD_SENTINEL:
                needs_upload = True

    if needs_upload:
        local_path = metadata.get("upload_local_path", "")
        filename = metadata.get("upload_filename", "")
        if not local_path:
            errors.append(
                "T_dokumen_kerjasama has PENDING_UPLOAD but upload_local_path is empty."
            )
        elif not Path(local_path).is_file():
            errors.append(f"upload_local_path does not exist: {local_path}")
        if not filename:
            errors.append(
                "T_dokumen_kerjasama has PENDING_UPLOAD but upload_filename is empty."
            )

    return {"errors": errors, "warnings": warnings}


def apply_staging(
    md_path: Path,
    folder_id: str | None = None,
    data_dir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Validate staging Markdown, upload file if pending, write to Sheets, and sync."""
    validation = validate_staging(md_path, data_dir=data_dir)
    if validation["errors"]:
        joined = "\n  - ".join(validation["errors"])
        raise ValueError(f"Staging validation failed:\n  - {joined}")

    metadata, tables = parse_staging_markdown(md_path)
    target_sheets_folder = folder_id or SHEETS_FOLDER_ID
    if not target_sheets_folder and not dry_run:
        raise ValueError(
            "Missing folder_id. Set GOOGLE_SHEETS_FOLDER_ID in .env or pass --folder-id."
        )

    plan: list[dict[str, Any]] = []
    for table in TABLES:
        rows = tables.get(table, [])
        inserts = [r for r in rows if r.get("_action") == "INSERT"]
        updates = [r for r in rows if r.get("_action") == "UPDATE"]
        reuses = [r for r in rows if r.get("_action") == "REUSE"]
        if inserts or updates or reuses:
            plan.append(
                {
                    "table": table,
                    "insert": len(inserts),
                    "update": len(updates),
                    "reuse": len(reuses),
                }
            )

    dok_rows = tables.get("T_dokumen_kerjasama", [])
    has_pending_upload = any(
        r.get("_action") in ("INSERT", "UPDATE")
        and r.get("link_dokumen") == _PENDING_UPLOAD_SENTINEL
        for r in dok_rows
    )
    upload_folder = (
        metadata.get("upload_folder_id") or DRIVE_DOCS_2026_SCANS_FOLDER_ID
    )

    if dry_run:
        return {
            "dry_run": True,
            "warnings": validation["warnings"],
            "upload": {
                "pending": has_pending_upload,
                "local_path": metadata.get("upload_local_path", ""),
                "folder_id": upload_folder,
                "filename": metadata.get("upload_filename", ""),
            },
            "tables": plan,
        }

    creds = get_credentials()
    drive = DriveClient(creds)
    sheets = SheetsClient(creds)

    uploaded_info: dict[str, Any] | None = None
    if has_pending_upload:
        uploaded_info = drive.upload_file(
            local_path=Path(metadata["upload_local_path"]),
            folder_id=upload_folder,
            name=metadata["upload_filename"],
        )
        uploaded_link = uploaded_info.get("webViewLink", "")
        for row in dok_rows:
            if row.get("link_dokumen") == _PENDING_UPLOAD_SENTINEL:
                row["link_dokumen"] = uploaded_link

    sheet_map = discover_table_spreadsheets(drive, target_sheets_folder)
    write_results: list[dict[str, Any]] = []

    for table in TABLES:
        rows = tables.get(table, [])
        inserts = [r for r in rows if r.get("_action") == "INSERT"]
        updates = [r for r in rows if r.get("_action") == "UPDATE"]
        if not inserts and not updates:
            continue

        info = sheet_map.get(table)
        if not info:
            raise ValueError(f"Google Sheet for table {table} not found in folder.")
        spreadsheet_id = info["id"]
        sheet_title = sheets.get_first_sheet_title(spreadsheet_id)
        headers, _ = sheets.read_table(spreadsheet_id, sheet_name=sheet_title)

        if inserts:
            values = [[r.get(col, "") for col in headers] for r in inserts]
            sheets.append_rows(spreadsheet_id, values, sheet_name=sheet_title)

        updated_count = 0
        for row in updates:
            values = [row.get(col, "") for col in headers]
            if not sheets.update_row_by_id(
                spreadsheet_id, row["id"], values, sheet_name=sheet_title
            ):
                raise ValueError(
                    f"Could not update {table} row id={row['id']} in Google Sheets."
                )
            updated_count += 1

        write_results.append(
            {
                "table": table,
                "inserted": len(inserts),
                "updated": updated_count,
            }
        )

    pull_results = pull_all_tables(
        folder_id=target_sheets_folder, data_dir=data_dir
    )
    push_results = push_all_tables(data_dir=data_dir)

    return {
        "dry_run": False,
        "warnings": validation["warnings"],
        "upload": uploaded_info,
        "writes": write_results,
        "pull": pull_results,
        "push": push_results,
    }
