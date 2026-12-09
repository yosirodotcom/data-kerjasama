"""Command-line entrypoint for data-kerjasama."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from data_kerjasama.checks import (
    find_mitra,
    find_person,
    get_categorical_values,
    get_mitra_history,
)
from data_kerjasama.config import DRIVE_DOCS_2026_SCANS_FOLDER_ID, STAGING_DIR
from data_kerjasama.drive_client import DriveClient, parse_file_id
from data_kerjasama.firestore_sync import push_all_tables
from data_kerjasama.staging import apply_staging, validate_staging
from data_kerjasama.tsv_sync import pull_all_tables

_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"


def _sanitize_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]+', "_", name).strip() or "downloaded_file"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="data-kerjasama",
        description="CLI toolkit for Polnep cooperation data.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    drive_parser = subparsers.add_parser("drive", help="Google Drive operations.")
    drive_sub = drive_parser.add_subparsers(dest="drive_command", required=True)

    list_parser = drive_sub.add_parser("list", help="List files in Google Drive.")
    list_parser.add_argument("--folder-id", help="Optional parent folder ID.")
    list_parser.add_argument(
        "--limit", type=int, default=10, help="Maximum number of files to return."
    )
    list_parser.add_argument("--query", help="Optional Drive query filter.")

    fetch_parser = drive_sub.add_parser(
        "fetch", help="Download a Drive file or export a Google Doc by ID or URL."
    )
    fetch_parser.add_argument("id_or_url", help="Drive/Docs file ID or URL.")
    fetch_parser.add_argument("--output", help="Optional local output path.")

    upload_parser = drive_sub.add_parser(
        "upload", help="Upload a local file to Google Drive."
    )
    upload_parser.add_argument("local_path", help="Local file path to upload.")
    upload_parser.add_argument(
        "--folder-id",
        default=DRIVE_DOCS_2026_SCANS_FOLDER_ID,
        help="Destination Drive folder ID (defaults to 2026/Scans).",
    )
    upload_parser.add_argument("--name", help="Optional target filename in Drive.")

    sheets_parser = subparsers.add_parser("sheets", help="Google Sheets operations.")
    sheets_sub = sheets_parser.add_subparsers(dest="sheets_command", required=True)

    pull_parser = sheets_sub.add_parser(
        "pull", help="Pull all 16 schema tables from Google Sheets to local TSV files."
    )
    pull_parser.add_argument("--folder-id", help="Drive folder ID containing tables.")
    pull_parser.add_argument("--output-dir", help="Local directory for TSV output.")
    pull_parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download all tables even if modifiedTime has not changed.",
    )

    firebase_parser = subparsers.add_parser(
        "firebase", help="Firebase / Cloud Firestore operations."
    )
    firebase_sub = firebase_parser.add_subparsers(
        dest="firebase_command", required=True
    )
    push_parser = firebase_sub.add_parser(
        "push", help="Sync local TSV tables to Cloud Firestore (diff-based)."
    )
    push_parser.add_argument(
        "--tables",
        nargs="*",
        help="Optional subset of table names to sync.",
    )
    push_parser.add_argument(
        "--force",
        action="store_true",
        help="Force upload all rows even if hashes match cached state.",
    )
    push_parser.add_argument(
        "--data-dir", help="Local directory containing TSV files."
    )

    sync_parser = subparsers.add_parser(
        "sync", help="Sync Google Sheets -> Local TSV -> Cloud Firestore."
    )
    sync_parser.add_argument("--folder-id", help="Drive folder ID containing tables.")
    sync_parser.add_argument(
        "--data-dir", help="Local directory containing TSV files."
    )
    sync_parser.add_argument(
        "--force",
        action="store_true",
        help="Force full pull from Sheets and full push to Firestore.",
    )

    check_parser = subparsers.add_parser(
        "check", help="Inspect local TSV reference data, mitra history, and persons."
    )
    check_sub = check_parser.add_subparsers(dest="check_command", required=True)

    cat_parser = check_sub.add_parser(
        "categories", help="List reference tables (N_*) and exact enum values."
    )
    cat_parser.add_argument("--data-dir", help="Local directory containing TSV files.")

    mitra_parser = check_sub.add_parser(
        "mitra", help="Search T_mitra and inspect existing cooperation history."
    )
    mitra_parser.add_argument("query", help="Mitra name substring or keywords.")
    mitra_parser.add_argument("--data-dir", help="Local directory containing TSV files.")

    person_parser = check_sub.add_parser(
        "person", help="Search T_person and their M_afiliasi_person records."
    )
    person_parser.add_argument("query", help="Person name substring.")
    person_parser.add_argument("--data-dir", help="Local directory containing TSV files.")

    staging_parser = subparsers.add_parser(
        "staging", help="Validate and apply Markdown extraction staging files."
    )
    staging_sub = staging_parser.add_subparsers(dest="staging_command", required=True)

    val_parser = staging_sub.add_parser(
        "validate", help="Validate a staging Markdown file against TSVs and FKs."
    )
    val_parser.add_argument("md_path", help="Path to the staging Markdown file.")
    val_parser.add_argument("--data-dir", help="Local directory containing TSV files.")

    apply_parser = staging_sub.add_parser(
        "apply", help="Apply a validated staging Markdown file to Drive, Sheets, TSV, and Firestore."
    )
    apply_parser.add_argument("md_path", help="Path to the staging Markdown file.")
    apply_parser.add_argument("--folder-id", help="Drive folder ID containing Sheets.")
    apply_parser.add_argument("--data-dir", help="Local directory containing TSV files.")
    apply_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and preview planned operations without writing.",
    )

    return parser


def _print_pull_summary(results: list[dict[str, Any]]) -> None:
    print(f"{'TABLE':<25} {'STATUS':<14} {'ROWS':>6}  SCHEMA CHECK")
    print("-" * 90)
    for item in results:
        if item["status"] == "MISSING_SHEET":
            check = "MISSING_SHEET"
        elif not item["missing_cols"] and not item["extra_cols"]:
            check = "OK"
        else:
            parts = []
            if item["missing_cols"]:
                parts.append(f"missing={item['missing_cols']}")
            if item["extra_cols"]:
                parts.append(f"extra={item['extra_cols']}")
            check = "; ".join(parts)
        print(f"{item['table']:<25} {item['status']:<14} {item['rows']:>6}  {check}")


def _print_push_summary(results: list[dict[str, Any]]) -> None:
    print(
        f"{'TABLE':<25} {'TOTAL':>6} {'UPSERTED':>8} {'DELETED':>7} {'SKIPPED':>7} {'EMPTY_ID':>8}"
    )
    print("-" * 70)
    for item in results:
        print(
            f"{item['table']:<25} {item['total']:>6} {item['upserted']:>8} "
            f"{item['deleted']:>7} {item['skipped']:>7} {item['empty_id']:>8}"
        )


def _handle_drive(args: argparse.Namespace) -> None:
    client = DriveClient()
    if args.drive_command == "list":
        files = client.list_files(
            folder_id=args.folder_id,
            page_size=args.limit,
            query=args.query,
        )
        if not files:
            print("No files found.")
            return

        print(f"{'NAME':<40} {'MIME TYPE':<42} {'ID':<35} LINK")
        print("-" * 140)
        for item in files:
            name = (item.get("name") or "")[:38]
            mime = (item.get("mimeType") or "")[:40]
            file_id = item.get("id") or ""
            link = item.get("webViewLink") or ""
            print(f"{name:<40} {mime:<42} {file_id:<35} {link}")
    elif args.drive_command == "fetch":
        file_id = parse_file_id(args.id_or_url)
        meta = client.get_file_metadata(file_id)
        name = meta.get("name") or file_id
        mime = meta.get("mimeType") or ""
        link = meta.get("webViewLink") or ""
        safe_name = _sanitize_filename(name)

        if args.output:
            dest = Path(args.output)
        elif mime == _GOOGLE_DOC_MIME:
            dest = STAGING_DIR / "downloads" / f"{safe_name}.txt"
        else:
            dest = STAGING_DIR / "downloads" / safe_name

        dest.parent.mkdir(parents=True, exist_ok=True)
        if mime == _GOOGLE_DOC_MIME:
            data = client.export_google_doc(file_id, mime_type="text/plain")
            dest.write_bytes(data)
        else:
            client.download_file(file_id, dest)

        print(f"ID   : {file_id}")
        print(f"Name : {name}")
        print(f"MIME : {mime}")
        print(f"Link : {link}")
        print(f"Saved: {dest}")
    elif args.drive_command == "upload":
        local_path = Path(args.local_path)
        uploaded = client.upload_file(
            local_path=local_path,
            folder_id=args.folder_id,
            name=args.name,
        )
        print(f"ID   : {uploaded.get('id', '')}")
        print(f"Name : {uploaded.get('name', '')}")
        print(f"Link : {uploaded.get('webViewLink', '')}")


def _handle_check(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir) if args.data_dir else None
    if args.check_command == "categories":
        data = get_categorical_values(data_dir=data_dir)
        for table, rows in data["references"].items():
            print(f"\n=== {table} ({len(rows)} rows) ===")
            for row in rows:
                print("  " + " | ".join(f"{k}={v}" for k, v in row.items() if v != ""))
        print("\n=== EXACT CASE-SENSITIVE CATEGORICAL VALUES ===")
        for table, cols in data["enums"].items():
            for col, vals in cols.items():
                print(f"  {table}.{col}: {vals}")
    elif args.check_command == "mitra":
        matches = find_mitra(args.query, data_dir=data_dir)
        if not matches:
            print(f"No mitra matched {args.query!r}.")
            return
        for m in matches:
            print(
                f"\n[MITRA] id={m['id']} | nama={m['mitra']} | kategori={m.get('kategori_mitra', '')} | sub={m.get('sub_kategori_mitra', '')}"
            )
            if m.get("alamat"):
                print(f"  alamat: {m['alamat']}")
            history = get_mitra_history(m["id"], data_dir=data_dir)
            if not history:
                print("  (no previous pengajuan/dokumen)")
                continue
            for h in history:
                flags = []
                if h["is_active"]:
                    flags.append("ACTIVE")
                if h["is_mou_candidate"]:
                    flags.append("MOU_INDUK_CANDIDATE")
                flag_str = f" [{' | '.join(flags)}]" if flags else ""
                print(
                    f"  - pengajuan={h['pengajuan_id']} dok={h['dokumen_id'] or '-'}{flag_str}"
                )
                print(
                    f"    {h['jenis_dokumen']} | {h['status_pengajuan']} | mulai={h['tanggal_mulai'] or '-'} s.d. {h['tanggal_berakhir'] or '-'} | nomor={h['nomor_dokumen'] or '-'}"
                )
                print(f"    judul/tentang: {h['judul_dokumen'] or h['tentang']}")
                if h["ref_dokumen_induk"]:
                    print(f"    ref_dokumen_induk: {h['ref_dokumen_induk']}")
    elif args.check_command == "person":
        matches = find_person(args.query, data_dir=data_dir)
        if not matches:
            print(f"No person matched {args.query!r}.")
            return
        for p in matches:
            affil_target = p["unit_nama"] or p["mitra_nama"] or "-"
            print(
                f"person_id={p['person_id']} | {p['salutation']} {p['nama']} | afiliasi_id={p['afiliasi_id'] or '-'} "
                f"| {p['jenis_afiliasi'] or '-'} ({affil_target}) | jabatan={p['jabatan'] or '-'} | aktif={p['status_aktif'] or '-'}"
            )


def _handle_staging(args: argparse.Namespace) -> None:
    md_path = Path(args.md_path)
    data_dir = Path(args.data_dir) if args.data_dir else None

    if args.staging_command == "validate":
        res = validate_staging(md_path, data_dir=data_dir)
        for w in res["warnings"]:
            print(f"[WARNING] {w}")
        for e in res["errors"]:
            print(f"[ERROR]   {e}")
        if res["errors"]:
            print(
                f"\nValidation FAILED ({len(res['errors'])} error(s), {len(res['warnings'])} warning(s))."
            )
            sys.exit(1)
        print(f"Validation OK ({len(res['warnings'])} warning(s)).")
    elif args.staging_command == "apply":
        res = apply_staging(
            md_path,
            folder_id=args.folder_id,
            data_dir=data_dir,
            dry_run=args.dry_run,
        )
        for w in res.get("warnings", []):
            print(f"[WARNING] {w}")

        if res.get("dry_run"):
            print("=== DRY RUN ===")
            up = res["upload"]
            if up["pending"]:
                print(
                    f"Would upload: {up['local_path']} -> folder {up['folder_id']} as {up['filename']}"
                )
            for item in res["tables"]:
                print(
                    f"  {item['table']:<25} INSERT={item['insert']} UPDATE={item['update']} REUSE={item['reuse']}"
                )
            return

        if res.get("upload"):
            print(
                f"[UPLOADED] {res['upload'].get('name')} -> {res['upload'].get('webViewLink')}"
            )
        print("\n[1/3] Google Sheets writes:")
        for w in res["writes"]:
            print(
                f"  {w['table']:<25} inserted={w['inserted']} updated={w['updated']}"
            )
        print("\n[2/3] Google Sheets -> Local TSV:")
        _print_pull_summary(res["pull"])
        print("\n[3/3] Local TSV -> Cloud Firestore:")
        _print_push_summary(res["push"])


def main(argv: Sequence[str] | None = None) -> None:
    """Parse CLI arguments and dispatch commands."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "drive":
        _handle_drive(args)
    elif args.command == "sheets" and args.sheets_command == "pull":
        out_dir = Path(args.output_dir) if args.output_dir else None
        results = pull_all_tables(
            folder_id=args.folder_id,
            data_dir=out_dir,
            force=args.force,
        )
        _print_pull_summary(results)
    elif args.command == "firebase" and args.firebase_command == "push":
        data_dir = Path(args.data_dir) if args.data_dir else None
        results = push_all_tables(
            data_dir=data_dir,
            tables=args.tables,
            force=args.force,
        )
        _print_push_summary(results)
    elif args.command == "sync":
        data_dir = Path(args.data_dir) if args.data_dir else None
        print("[1/2] Pulling Google Sheets -> Local TSV...")
        pull_results = pull_all_tables(
            folder_id=args.folder_id,
            data_dir=data_dir,
            force=args.force,
        )
        _print_pull_summary(pull_results)

        print("\n[2/2] Pushing Local TSV -> Cloud Firestore...")
        push_results = push_all_tables(
            data_dir=data_dir,
            force=args.force,
        )
        _print_push_summary(push_results)
    elif args.command == "check":
        _handle_check(args)
    elif args.command == "staging":
        _handle_staging(args)


if __name__ == "__main__":
    main()
