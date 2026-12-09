"""Command-line entrypoint for data-kerjasama."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Sequence

from data_kerjasama.drive_client import DriveClient
from data_kerjasama.firestore_sync import push_all_tables
from data_kerjasama.tsv_sync import pull_all_tables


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


def main(argv: Sequence[str] | None = None) -> None:
    """Parse CLI arguments and dispatch commands."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "drive" and args.drive_command == "list":
        client = DriveClient()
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


if __name__ == "__main__":
    main()
