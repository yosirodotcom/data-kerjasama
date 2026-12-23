"""Command-line entrypoint for data-kerjasama."""

from __future__ import annotations

import argparse
import csv
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence
import sys

from data_kerjasama.calendar_client import (
    CALENDAR_PEJABAT_OFF_DUTY,
    CalendarClient,
)
from data_kerjasama.checks import (
    find_mitra,
    find_person,
    get_categorical_values,
    get_mitra_history,
)
from data_kerjasama.config import (
    DRIVE_DOCS_2026_SCANS_FOLDER_ID,
    DRIVE_SPKSE_2026_FOLDER_ID,
    DRIVE_SPKSE_FOLDER_ID,
    LAPORKERMA_DEBUG_PORT,
    LAPORKERMA_PASSWORD,
    LAPORKERMA_USERNAME,
    STAGING_DIR,
)
from data_kerjasama.dates import format_date_id
from data_kerjasama.config import DATA_DIR
from data_kerjasama.drive_client import DriveClient, parse_file_id
from data_kerjasama.firestore_sync import push_all_tables
from data_kerjasama.laporkerma_bot import LaporKermaBot
from data_kerjasama.laporkerma_data import (
    get_laporkerma_doc,
    load_laporkerma_records,
    mark_laporkerma_status,
)
from data_kerjasama.spkse_comments import sync_spkse_comments_to_tasks
from data_kerjasama.staging import apply_staging, validate_staging
from data_kerjasama.tasks_client import (
    TASK_LIST_DRAFTING,
    TasksClient,
    build_drafting_notes,
    replace_wa_checklist_in_notes,
)
from data_kerjasama.timeline import (
    build_firestore_timeline,
    init_timeline,
    load_timelines,
    pull_gtasks_dates_to_timelines,
    render_wa_checklist_from_timeline,
    save_timelines,
    sync_timeline_to_gtasks,
    update_timeline_step,
)
from data_kerjasama.trace import trace_entity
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

    find_spkse_parser = drive_sub.add_parser(
        "find-spkse",
        help="Search SPKSe (and optionally all Drive) by fullText content matches.",
    )
    find_spkse_parser.add_argument(
        "terms",
        nargs="+",
        help="Content keywords (mitra name, signatory, Polnep PIC/unit, topic, or doc number).",
    )
    find_spkse_parser.add_argument(
        "--folder-id",
        action="append",
        help="Optional parent folder ID override (repeatable).",
    )
    find_spkse_parser.add_argument(
        "--all-drive",
        action="store_true",
        help="Search across all Drive instead of restricting to SPKSe folders.",
    )
    find_spkse_parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum results per search term (default: 20).",
    )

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

    trace_parser = check_sub.add_parser(
        "trace",
        help="Trace a person or mitra across local DB and SPKSe Google Drive.",
    )
    trace_parser.add_argument("query", help="Person or mitra name to trace.")
    trace_parser.add_argument(
        "--alias",
        action="append",
        default=[],
        help="Additional spelling or keyword to search (repeatable).",
    )
    trace_parser.add_argument(
        "--no-spkse",
        action="store_true",
        help="Skip SPKSe Google Drive search.",
    )
    trace_parser.add_argument(
        "--inspect-limit",
        type=int,
        default=5,
        help="Maximum SPKSe Google Docs to export and inspect (default: 5).",
    )
    trace_parser.add_argument("--data-dir", help="Local directory containing TSV files.")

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

    lk_parser = subparsers.add_parser(
        "laporkerma", help="LaporKerma queue inspection, form filling, and status sync."
    )
    lk_sub = lk_parser.add_subparsers(dest="laporkerma_command", required=True)

    lk_list = lk_sub.add_parser(
        "list", help="List cooperation documents pending LaporKerma reporting."
    )
    lk_list.add_argument(
        "--include-empty",
        action="store_true",
        help="Include rows with empty/FALSE/0 status_laporkerma.",
    )
    lk_list.add_argument(
        "--min-year",
        type=int,
        help="Optional minimum tanggal_penetapan year (used with --include-empty).",
    )
    lk_list.add_argument("--data-dir", help="Local directory containing TSV files.")

    lk_show = lk_sub.add_parser(
        "show", help="Show mapped LaporKerma form fields for one document."
    )
    lk_show.add_argument("doc_id", help="Document ID (or prefix / exact Nomor_Dokumen).")
    lk_show.add_argument("--data-dir", help="Local directory containing TSV files.")

    lk_login = lk_sub.add_parser(
        "login", help="Open persistent Chrome bot profile on LaporKerma login page."
    )
    lk_login.add_argument("--profile-dir", help="Custom Chrome user-data-dir path.")
    lk_login.add_argument(
        "--port",
        type=int,
        default=LAPORKERMA_DEBUG_PORT,
        help=f"Remote debugging port for persistent Chrome (default: {LAPORKERMA_DEBUG_PORT}).",
    )

    lk_fill = lk_sub.add_parser(
        "fill", help="Download Drive PDF and auto-fill LaporKerma form in Chrome."
    )
    lk_fill.add_argument("doc_id", help="Document ID (or prefix / exact Nomor_Dokumen).")
    lk_fill.add_argument(
        "--add-mitra",
        action="store_true",
        help="Allow auto-adding missing partners via LaporKerma modal (disabled by default).",
    )
    lk_fill.add_argument("--username", help="Optional LaporKerma username.")
    lk_fill.add_argument("--password", help="Optional LaporKerma password.")
    lk_fill.add_argument("--profile-dir", help="Custom Chrome user-data-dir path.")
    lk_fill.add_argument(
        "--port",
        type=int,
        default=LAPORKERMA_DEBUG_PORT,
        help=f"Remote debugging port to attach to persistent Chrome (default: {LAPORKERMA_DEBUG_PORT}).",
    )
    lk_fill.add_argument(
        "--no-wait-save",
        action="store_true",
        help="Return immediately after filling without waiting for Save redirect.",
    )
    lk_fill.add_argument(
        "--save-timeout",
        type=int,
        default=900,
        help="Timeout in seconds while waiting for manual Save in Chrome (default: 900).",
    )
    lk_fill.add_argument("--folder-id", help="Drive folder ID containing Sheets.")
    lk_fill.add_argument("--data-dir", help="Local directory containing TSV files.")

    lk_done = lk_sub.add_parser(
        "mark-done",
        help="Update status_laporkerma across Google Sheets, local TSV, and Firestore.",
    )
    lk_done.add_argument("doc_id", help="Document ID (or prefix / exact Nomor_Dokumen).")
    lk_done.add_argument(
        "--status",
        default="SUDAH",
        help="Target status_laporkerma value (default: SUDAH).",
    )
    lk_done.add_argument("--folder-id", help="Drive folder ID containing Sheets.")
    lk_done.add_argument("--data-dir", help="Local directory containing TSV files.")

    lk_add_mitra = lk_sub.add_parser(
        "add-mitra",
        help="Add missing partners on the currently open Chrome form and wait for Save.",
    )
    lk_add_mitra.add_argument(
        "doc_id", help="Document ID (or prefix / exact Nomor_Dokumen)."
    )
    lk_add_mitra.add_argument("--profile-dir", help="Custom Chrome user-data-dir path.")
    lk_add_mitra.add_argument(
        "--port",
        type=int,
        default=LAPORKERMA_DEBUG_PORT,
        help=f"Remote debugging port to attach to persistent Chrome (default: {LAPORKERMA_DEBUG_PORT}).",
    )
    lk_add_mitra.add_argument(
        "--no-wait-save",
        action="store_true",
        help="Return immediately after adding mitra without waiting for Save redirect.",
    )
    lk_add_mitra.add_argument(
        "--save-timeout",
        type=int,
        default=900,
        help="Timeout in seconds while waiting for manual Save in Chrome (default: 900).",
    )
    lk_add_mitra.add_argument("--folder-id", help="Drive folder ID containing Sheets.")
    lk_add_mitra.add_argument("--data-dir", help="Local directory containing TSV files.")

    tasks_parser = subparsers.add_parser("tasks", help="Google Tasks operations.")
    tasks_sub = tasks_parser.add_subparsers(dest="tasks_command", required=True)

    tasks_sub.add_parser("lists", help="List all Google Task Lists.")

    t_list = tasks_sub.add_parser("list", help="List tasks in a named Task List.")
    t_list.add_argument("list_name", help="Task List title.")
    t_list.add_argument(
        "--all",
        action="store_true",
        help="Include completed tasks.",
    )

    t_add = tasks_sub.add_parser("add", help="Add a task to a Task List.")
    t_add.add_argument("list_name", help="Task List title (created if missing).")
    t_add.add_argument("title", help="Task title.")
    t_add.add_argument("--notes", default="", help="Optional task notes.")
    t_add.add_argument("--due", help="Optional due date (YYYY-MM-DD).")
    t_add.add_argument("--parent", help="Optional parent task ID to create a subtask.")
    t_add.add_argument(
        "--with-checklist",
        action="store_true",
        help="Automatically attach the 13 standard Drafting Dokumen subtasks.",
    )
    t_add.add_argument("--jenis", default="PKS", help="Document type (e.g. PKS, MoU, PSM).")
    t_add.add_argument("--inisiasi", default="", help="Initiator ('Mitra' or Polnep unit).")
    t_add.add_argument("--pic-polnep", dest="pic_polnep", default="", help="PIC Polnep name.")
    t_add.add_argument("--pic-mitra", dest="pic_mitra", default="", help="PIC Mitra name.")
    t_add.add_argument(
        "--ref-pengajuan",
        dest="ref_pengajuan",
        default="",
        help="Optional T_pengajuan_kerjasama ID to link this task.",
    )

    t_update = tasks_sub.add_parser("update", help="Update fields on a task.")
    t_update.add_argument("list_name", help="Task List title.")
    t_update.add_argument("task_id", help="Task ID.")
    t_update.add_argument("--title", help="New task title.")
    t_update.add_argument("--notes", help="New task notes.")
    t_update.add_argument("--due", help="New due date (YYYY-MM-DD).")

    t_done = tasks_sub.add_parser("done", help="Mark a task as completed.")
    t_done.add_argument("list_name", help="Task List title.")
    t_done.add_argument("task_id", help="Task ID.")

    t_log = tasks_sub.add_parser(
        "log", help="Append a timestamped progress log entry to a task's notes."
    )
    t_log.add_argument("list_name", help="Task List title.")
    t_log.add_argument("task_id", help="Task ID.")
    t_log.add_argument("message", help="Progress log message.")
    t_log.add_argument("--posisi", help="Optional updated Posisi Dokumen.")

    t_spkse = tasks_sub.add_parser(
        "check-spkse-comments",
        help="Scan SPKSe Google Docs (2026+) for unanswered comments and optionally sync to Drafting Dokumen.",
    )
    t_spkse.add_argument(
        "--sync",
        action="store_true",
        help="Write matched comments into Google Tasks Drafting Dokumen notes.",
    )
    t_spkse.add_argument(
        "--min-year",
        type=int,
        default=2026,
        help="Minimum SPKSe year folder to scan (default: 2026).",
    )

    tl_parser = subparsers.add_parser(
        "timeline",
        help="Manage 8-step (PKS) / 7-step (non-PKS) pengajuan timelines and sync to Firestore.",
    )
    tl_sub = tl_parser.add_subparsers(dest="timeline_command", required=True)

    tl_init = tl_sub.add_parser("init", help="Initialize a timeline entry in timelines.json.")
    tl_init.add_argument("pengajuan_id", help="T_pengajuan_kerjasama ID.")
    tl_init.add_argument("--jenis", help="Document type (auto-read from T_pengajuan_kerjasama.tsv if omitted).")
    tl_init.add_argument("--task-id", dest="task_id", help="Linked Google Tasks task ID.")
    tl_init.add_argument("--start", help="Optional initial tanggal_mulai for step 1 (YYYY-MM-DD).")
    tl_init.add_argument("--data-dir", help="Local directory containing TSV files and timelines.json.")

    tl_set = tl_sub.add_parser("set", help="Update dates, pelaksana, or skip flag of a timeline step.")
    tl_set.add_argument("pengajuan_id", help="T_pengajuan_kerjasama ID.")
    tl_set.add_argument("step", help="Step number (1..8) or step code (e.g. spkse, diskusi_reviu).")
    tl_set.add_argument("--start", help="tanggal_mulai (YYYY-MM-DD; pass empty string to clear).")
    tl_set.add_argument("--end", help="tanggal_selesai (YYYY-MM-DD; pass empty string to clear).")
    tl_set.add_argument("--pelaksana", help="Actor name (e.g. 'PIC' or 'Unit Kerja Sama').")
    skip_group = tl_set.add_mutually_exclusive_group()
    skip_group.add_argument("--skip", action="store_true", help="Mark this step as not needed (skipped).")
    skip_group.add_argument("--unskip", action="store_true", help="Restore a skipped step.")
    tl_set.add_argument("--no-chain", action="store_true", help="Do not auto-fill Step 2 start date when Step 1 finishes.")
    tl_set.add_argument("--sync", action="store_true", help="Also update linked Google Task WA block and push to Firestore.")
    tl_set.add_argument("--data-dir", help="Local directory containing TSV files and timelines.json.")

    tl_show = tl_sub.add_parser("show", help="Display a pengajuan timeline table (and optional WA checklist).")
    tl_show.add_argument("pengajuan_id", help="T_pengajuan_kerjasama ID.")
    tl_show.add_argument("--wa", action="store_true", help="Print WA-copyable checklist block.")
    tl_show.add_argument("--data-dir", help="Local directory containing TSV files and timelines.json.")

    tl_link = tl_sub.add_parser("link", help="Link a timeline entry to a Google Tasks Drafting Dokumen task.")
    tl_link.add_argument("pengajuan_id", help="T_pengajuan_kerjasama ID.")
    tl_link.add_argument("google_task_id", help="Google Tasks parent task ID.")
    tl_link.add_argument("--data-dir", help="Local directory containing TSV files and timelines.json.")

    tl_sync = tl_sub.add_parser("sync", help="Sync timelines with Google Tasks and push T_pengajuan_kerjasama to Firestore.")
    tl_sync.add_argument("--from-gtasks", action="store_true", help="Backfill empty dates from completed Google Tasks subtasks.")
    tl_sync.add_argument("--to-gtasks", action="store_true", help="Update WA checklist block in linked Google Tasks notes.")
    tl_sync.add_argument("--force", action="store_true", help="Force push all T_pengajuan_kerjasama rows to Firestore.")
    tl_sync.add_argument("--data-dir", help="Local directory containing TSV files and timelines.json.")

    cal_parser = subparsers.add_parser("calendar", help="Google Calendar operations.")
    cal_sub = cal_parser.add_subparsers(dest="calendar_command", required=True)

    cal_sub.add_parser("lists", help="List accessible Google Calendars.")

    c_list = cal_sub.add_parser("list", help="List upcoming calendar events.")
    c_list.add_argument(
        "--calendar",
        default=CALENDAR_PEJABAT_OFF_DUTY,
        help=f"Calendar name (default: {CALENDAR_PEJABAT_OFF_DUTY}).",
    )
    c_list.add_argument(
        "--from",
        dest="time_from",
        default=date.today().isoformat(),
        help="Start date filter YYYY-MM-DD (default: today).",
    )
    c_list.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum number of events (default: 50).",
    )

    c_add = cal_sub.add_parser("add", help="Add an all-day event to a calendar.")
    c_add.add_argument("summary", help="Event title/summary.")
    c_add.add_argument("--start", required=True, help="Start date (YYYY-MM-DD).")
    c_add.add_argument(
        "--end",
        help="Inclusive end date (YYYY-MM-DD, defaults to --start).",
    )
    c_add.add_argument(
        "--calendar",
        default=CALENDAR_PEJABAT_OFF_DUTY,
        help=f"Calendar name (default: {CALENDAR_PEJABAT_OFF_DUTY}).",
    )
    c_add.add_argument("--desc", default="", help="Optional event description.")

    c_del = cal_sub.add_parser("delete", help="Delete an event from a calendar.")
    c_del.add_argument("event_id", help="Event ID.")
    c_del.add_argument(
        "--calendar",
        default=CALENDAR_PEJABAT_OFF_DUTY,
        help=f"Calendar name (default: {CALENDAR_PEJABAT_OFF_DUTY}).",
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
    elif args.drive_command == "find-spkse":
        if args.all_drive:
            folder_ids = None
            mime_types = None
        else:
            folder_ids = args.folder_id or [
                DRIVE_SPKSE_2026_FOLDER_ID,
                DRIVE_SPKSE_FOLDER_ID,
            ]
            mime_types = [
                _GOOGLE_DOC_MIME,
                "application/pdf",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ]
        matches = client.search_fulltext(
            args.terms,
            folder_ids=folder_ids,
            mime_types=mime_types,
            page_size=args.limit,
        )
        if not matches:
            print("No matching files found.")
            return

        total_terms = len({t.strip().lower() for t in args.terms if t.strip()})
        print(f"{'SCORE':<7} {'NAME':<42} {'ID':<46} {'MATCHED':<32} LINK")
        print("-" * 165)
        for item in matches:
            matched_terms = item.get("matched_terms", [])
            score = f"{len(matched_terms)}/{total_terms}"
            name = (item.get("name") or "")[:40]
            file_id = item.get("id") or ""
            matched = ", ".join(matched_terms)[:30]
            link = item.get("webViewLink") or ""
            print(f"{score:<7} {name:<42} {file_id:<46} {matched:<32} {link}")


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
    elif args.check_command == "trace":
        res = trace_entity(
            args.query,
            extra_terms=args.alias,
            data_dir=data_dir,
            include_spkse=not args.no_spkse,
            inspect_limit=args.inspect_limit,
        )
        print(f"=== TRACE: {res['query']} (terms: {', '.join(res['terms'])}) ===")

        print("\n[1] Database Kerja Sama (Person & Riwayat)")
        if not res["persons"]:
            print("  (tidak ada person yang cocok di T_person)")
        else:
            for p in res["persons"]:
                affil_target = p["unit_nama"] or p["mitra_nama"] or "-"
                print(
                    f"  - person_id={p['person_id']} | {p['salutation']} {p['nama']} "
                    f"| afiliasi_id={p['afiliasi_id'] or '-'} | {p['jenis_afiliasi'] or '-'} ({affil_target}) "
                    f"| jabatan={p['jabatan'] or '-'} | aktif={p['status_aktif'] or '-'}"
                )
            if not res["person_history"]:
                print("  Riwayat kerja sama: (tidak ada)")
            else:
                print(f"  Riwayat kerja sama ({len(res['person_history'])}):")
                for h in res["person_history"]:
                    mitra_str = ", ".join(h["mitra_names"]) or "-"
                    roles_str = ", ".join(h["roles"]) or "-"
                    tgl_peng = format_date_id(h["tanggal_pengajuan"]) or "-"
                    tgl_mulai = format_date_id(h["tanggal_mulai"]) or "-"
                    tgl_akhir = format_date_id(h["tanggal_berakhir"]) or "-"
                    print(
                        f"    * pengajuan={h['pengajuan_id']} (tgl={tgl_peng}) | dok={h['dokumen_id'] or '-'} "
                        f"| {h['jenis_dokumen']} | {h['status_pengajuan']} | nomor={h['nomor_dokumen'] or '-'}"
                    )
                    print(
                        f"      mitra={mitra_str} | peran={roles_str} | berlaku={tgl_mulai} s.d. {tgl_akhir}"
                    )
                    if h["tentang"]:
                        print(f"      tentang={h['tentang']}")

        print("\n[2] Database Kerja Sama (Mitra)")
        if not res["mitra_histories"]:
            print("  (tidak ada mitra yang cocok di T_mitra)")
        else:
            for entry in res["mitra_histories"]:
                m = entry["mitra"]
                print(
                    f"  - mitra_id={m['id']} | {m['mitra']} ({m.get('kategori_mitra', '')})"
                )
                if not entry["history"]:
                    print("    (belum ada riwayat pengajuan/dokumen)")
                for h in entry["history"]:
                    tgl_mulai = format_date_id(h["tanggal_mulai"]) or "-"
                    tgl_akhir = format_date_id(h["tanggal_berakhir"]) or "-"
                    print(
                        f"    * pengajuan={h['pengajuan_id']} | {h['jenis_dokumen']} | {h['status_pengajuan']} "
                        f"| nomor={h['nomor_dokumen'] or '-'} | {tgl_mulai} s.d. {tgl_akhir}"
                    )

        print("\n[3] SPKSe Google Drive")
        if args.no_spkse:
            print("  (dilewati karena --no-spkse)")
        elif not res["spkse_matches"]:
            print("  (tidak ditemukan dokumen SPKSe yang cocok)")
        else:
            for item in res["spkse_matches"]:
                mod_raw = (item.get("modifiedTime") or "")[:10]
                mod_fmt = format_date_id(mod_raw) or "-"
                matched = ", ".join(item.get("matched_terms", []))
                print(
                    f"  - {item.get('name')} | modified={mod_fmt} | matched=[{matched}]"
                )
                print(f"    link={item.get('webViewLink') or '-'}")
                insp = item.get("inspection")
                if insp:
                    status_lbl = (
                        "TEMPLATE KOSONG" if insp["is_blank_template"] else "TERISI"
                    )
                    print(
                        f"    status={status_lbl} | peran={insp['role_hint']} "
                        f"| pemohon={insp['pemohon'] or '-'} | mitra={insp['nama_mitra'] or '-'}"
                    )
                    if insp["nama_kegiatan"]:
                        print(f"    kegiatan={insp['nama_kegiatan']}")
                elif item.get("inspection_error"):
                    print(f"    inspection_error={item['inspection_error']}")

        print(
            "\n[Reminder] Lanjutkan pengecekan Google Tasks (Drafting Dokumen / Penawaran Kerja Sama / Task Rutin) & WhatsApp MCP sesuai skill lacak-kerjasama."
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


def _run_mark_done(
    doc_id: str,
    *,
    status: str,
    folder_id: str | None,
    data_dir: Path | None,
) -> None:
    res = mark_laporkerma_status(
        doc_id,
        status=status,
        folder_id=folder_id,
        data_dir=data_dir,
    )
    print(
        f"[SHEETS] T_dokumen_kerjasama id={res['doc_id']} ({res['nomor_dokumen']}): "
        f"status_laporkerma '{res['old_status']}' -> '{res['new_status']}'"
    )
    print("\n[1/2] Google Sheets -> Local TSV:")
    _print_pull_summary(res["pull"])
    print("\n[2/2] Local TSV -> Cloud Firestore:")
    _print_push_summary(res["push"])


def _handle_laporkerma(args: argparse.Namespace) -> None:
    cmd = args.laporkerma_command
    data_dir = Path(args.data_dir) if getattr(args, "data_dir", None) else None

    if cmd == "list":
        records = load_laporkerma_records(
            data_dir=data_dir,
            include_empty=args.include_empty,
            min_year=args.min_year,
        )
        if not records:
            print("Tidak ada dokumen dengan status LaporKerma pending.")
            return
        print(
            f"{'ID':<10} {'JENIS':<20} {'TGL MULAI':<12} {'NOMOR':<30} {'PDF':<4} MITRA"
        )
        print("-" * 115)
        for rec in records:
            tgl = format_date_id(rec["Tanggal_Mulai_ISO"]) or "-"
            pdf_flag = "OK" if rec["link_dokumen"] else "-"
            jenis = rec["Jenis_Dokumen_Kerja_Sama"][:18]
            nomor = rec["Nomor_Dokumen"][:28]
            print(
                f"{rec['doc_id']:<10} {jenis:<20} {tgl:<12} {nomor:<30} {pdf_flag:<4} {rec['Mitra']}"
            )
        print(f"\nTotal: {len(records)} dokumen.")
    elif cmd == "show":
        rec = get_laporkerma_doc(args.doc_id, data_dir=data_dir)
        print(f"ID                   : {rec['doc_id']}")
        print(f"Status LaporKerma    : {rec['status_laporkerma'] or '(kosong)'}")
        print(f"Status Aktif         : {rec['Status']}")
        print(f"Jenis Dokumen        : {rec['Jenis_Dokumen_Kerja_Sama']}")
        print(f"Nomor Dokumen        : {rec['Nomor_Dokumen']}")
        print(f"Dasar MoU            : {rec['MOU'] or '-'}")
        print(f"Judul LaporKerma     : {rec['Judul_Kerja_Sama']}")
        print(f"Deskripsi            : {rec['Deskripsi'] or '-'}")
        print(
            f"Tanggal Penetapan    : {format_date_id(rec['Tanggal_Penetapan_ISO']) or '-'}"
        )
        print(
            f"Tanggal Mulai - Akhir: {format_date_id(rec['Tanggal_Mulai_ISO']) or '-'} s.d. "
            f"{format_date_id(rec['Tanggal_Berakhir_ISO']) or '-'}"
        )
        print(f"Link Dokumen (Drive) : {rec['link_dokumen'] or '-'}")
        print(
            f"Penandatangan POLNEP : {rec['Nama_Penandatangan_Polnep'] or '-'} "
            f"({rec['Jabatan_Penandatangan_Polnep'] or '-'})"
        )
        print(
            f"PIC POLNEP           : {rec['PIC_Polnep'] or '-'} "
            f"({rec['Jabatan_PIC_Polnep'] or '-'})"
        )
        print(
            f"Unit Pelaksana       : {', '.join(rec['Unit_Pelaksana']) if rec['Unit_Pelaksana'] else '-'}"
        )
        for i, m in enumerate(rec["Mitra_List"], start=1):
            print(
                f"Mitra {i}              : {m['nama']} | Klasifikasi={m['klasifikasi'] or '-'} | Negara={m['negara'] or '-'}"
            )
            print(
                f"  TTD Mitra          : {m['ttd_nama'] or '-'} ({m['ttd_jabatan'] or '-'})"
            )
            print(
                f"  PIC Mitra          : {m['pic_nama'] or '-'} ({m['pic_jabatan'] or '-'})"
            )
        print(f"Bentuk Kegiatan      : {rec['Kegiatan'] or '-'}")
        print(
            f"Nilai Kontrak/Angg/Inc: {rec['Nilai_Kontrak'] or '-'} / {rec['alokasi_anggaran'] or '-'} / {rec['income_generate'] or '-'}"
        )
        print(f"Sasaran              : {rec['Sasaran'] or '-'}")
        print(f"Indikator Kinerja    : {rec['Indikator_Kinerja'] or '-'}")
        print(
            f"Luaran               : {rec['Luaran_Jumlah'] or '-'} {rec['Luaran_Satuan'] or ''} - {rec['Luaran'] or '-'}"
        )
        print(f"Link Laporan Kegiatan: {rec['Link_Laporan_Kegiatan'] or '-'}")
    elif cmd == "login":
        profile_dir = Path(args.profile_dir) if args.profile_dir else None
        bot = LaporKermaBot(user_data_dir=profile_dir, debug_port=args.port)
        bot.launch_persistent_browser()
    elif cmd == "fill":
        rec = get_laporkerma_doc(args.doc_id, data_dir=data_dir)
        profile_dir = Path(args.profile_dir) if args.profile_dir else None
        bot = LaporKermaBot(user_data_dir=profile_dir, debug_port=args.port)
        wait_for_save = not args.no_wait_save
        ok = bot.fill_record(
            rec,
            allow_add_mitra=args.add_mitra,
            username=args.username or LAPORKERMA_USERNAME,
            password=args.password or LAPORKERMA_PASSWORD,
            wait_for_save=wait_for_save,
            save_timeout=args.save_timeout,
        )
        if not ok:
            sys.exit(2 if bot.last_missing_mitras else 1)
        if wait_for_save:
            _run_mark_done(
                rec["doc_id"],
                status="SUDAH",
                folder_id=args.folder_id,
                data_dir=data_dir,
            )
    elif cmd == "add-mitra":
        rec = get_laporkerma_doc(args.doc_id, data_dir=data_dir)
        profile_dir = Path(args.profile_dir) if args.profile_dir else None
        bot = LaporKermaBot(user_data_dir=profile_dir, debug_port=args.port)
        wait_for_save = not args.no_wait_save
        ok = bot.add_missing_mitras_on_current_form(
            rec,
            wait_for_save=wait_for_save,
            save_timeout=args.save_timeout,
        )
        if not ok:
            sys.exit(1)
        if wait_for_save:
            _run_mark_done(
                rec["doc_id"],
                status="SUDAH",
                folder_id=args.folder_id,
                data_dir=data_dir,
            )
    elif cmd == "mark-done":
        rec = get_laporkerma_doc(args.doc_id, data_dir=data_dir)
        _run_mark_done(
            rec["doc_id"],
            status=args.status,
            folder_id=args.folder_id,
            data_dir=data_dir,
        )


def _format_due_display(due_str: str | None) -> str:
    if not due_str:
        return ""
    return format_date_id(due_str[:10])


def _handle_tasks(args: argparse.Namespace) -> None:
    client = TasksClient()
    cmd = args.tasks_command
    if cmd == "lists":
        items = client.list_tasklists()
        if not items:
            print("No task lists found.")
            return
        for tl in items:
            print(f"{tl['id']}\t{tl.get('title', '')}")
    elif cmd == "list":
        tl = client.get_tasklist_by_title(args.list_name)
        if not tl:
            print(f"Task list not found: {args.list_name}")
            sys.exit(1)
        tasks = client.list_tasks(tl["id"], show_completed=args.all)
        parents: list[dict[str, Any]] = []
        children_by_parent: dict[str, list[dict[str, Any]]] = {}
        for t in tasks:
            pid = t.get("parent")
            if pid:
                children_by_parent.setdefault(pid, []).append(t)
            else:
                parents.append(t)
        total_subtasks = sum(len(v) for v in children_by_parent.values())
        sub_info = f", {total_subtasks} subtasks" if total_subtasks else ""
        print(f"=== {tl['title']} ({len(parents)} tasks{sub_info}) ===")
        for t in parents:
            mark = "[x]" if t.get("status") == "completed" else "[ ]"
            due = _format_due_display(t.get("due"))
            due_part = f" (due: {due})" if due else ""
            print(f"{mark} {t.get('title', '')}{due_part}  [id: {t['id']}]")
            notes = (t.get("notes") or "").strip()
            if notes:
                first_line = notes.splitlines()[0]
                if len(notes.splitlines()) > 1:
                    first_line += " ..."
                print(f"    {first_line}")
            subs = sorted(
                children_by_parent.get(t["id"], []),
                key=lambda s: s.get("position", ""),
            )
            for sub in subs:
                smark = "[x]" if sub.get("status") == "completed" else "[ ]"
                print(f"  └─ {smark} {sub.get('title', '')}  [id: {sub['id']}]")
    elif cmd == "add":
        tl = client.get_or_create_tasklist(args.list_name)
        notes = args.notes
        if args.with_checklist and not args.parent and not notes.strip():
            notes = build_drafting_notes(
                jenis=args.jenis,
                inisiasi=args.inisiasi,
                pic_polnep=args.pic_polnep,
                pic_mitra=args.pic_mitra,
                ref_pengajuan=args.ref_pengajuan,
            )
        created = client.add_task(
            tl["id"],
            args.title,
            notes=notes,
            due=args.due,
            parent=args.parent,
        )
        due = _format_due_display(created.get("due"))
        due_part = f" (due: {due})" if due else ""
        print(f"Created in '{tl['title']}': {created['title']}{due_part} [id: {created['id']}]")
        if args.with_checklist and not args.parent:
            subs = client.add_drafting_subtasks(
                tl["id"], created["id"], jenis=args.jenis
            )
            print(f"  Added {len(subs)} standard Drafting Dokumen subtasks ({args.jenis}).")
    elif cmd == "update":
        tl = client.get_tasklist_by_title(args.list_name)
        if not tl:
            print(f"Task list not found: {args.list_name}")
            sys.exit(1)
        updated = client.update_task(
            tl["id"],
            args.task_id,
            title=args.title,
            notes=args.notes,
            due=args.due,
        )
        print(f"Updated in '{tl['title']}': {updated.get('title', '')} [id: {updated['id']}]")
    elif cmd == "done":
        tl = client.get_tasklist_by_title(args.list_name)
        if not tl:
            print(f"Task list not found: {args.list_name}")
            sys.exit(1)
        updated = client.complete_task(tl["id"], args.task_id)
        print(f"Completed in '{tl['title']}': {updated.get('title', '')} [id: {updated['id']}]")
    elif cmd == "log":
        tl = client.get_tasklist_by_title(args.list_name)
        if not tl:
            print(f"Task list not found: {args.list_name}")
            sys.exit(1)
        updated = client.append_log(
            tl["id"],
            args.task_id,
            message=args.message,
            posisi_dokumen=args.posisi,
        )
        print(f"Logged in '{tl['title']}': {updated.get('title', '')} [id: {updated['id']}]")
    elif cmd == "check-spkse-comments":
        result = sync_spkse_comments_to_tasks(
            min_year=args.min_year, apply=args.sync
        )
        folders = ", ".join(f["name"] for f in result["year_folders"]) or "(none)"
        print(f"Scanned SPKSe year folders: {folders}")
        print(f"Total pending unanswered comments: {result['total_pending']}")
        if result["matched"]:
            print(f"\n=== Matched to Drafting Dokumen ({len(result['matched'])} tasks) ===")
            for m in result["matched"]:
                tag = " [SYNCED]" if m["updated"] else ""
                print(f"- {m['task_title']}{tag}")
                for c in m["comments"]:
                    print(f"    [{c['timestamp_wib']}] {c['author']}: {c['content']}")
                    print(f"    {c['url']}")
        if result["unmatched"]:
            print(f"\n=== Unmatched SPKSe Docs ({len(result['unmatched'])} docs) ===")
            for u in result["unmatched"]:
                print(f"- [{u['year']}] {u['file_name']} ({len(u['comments'])} comments)")
                for c in u["comments"]:
                    print(f"    [{c['timestamp_wib']}] {c['author']}: {c['content']}")
                    print(f"    {c['url']}")
        if result["cleared_tasks"]:
            print(f"\nCleared stale comments from: {', '.join(result['cleared_tasks'])}")


def _format_event_dates(event: dict[str, Any]) -> str:
    start = event.get("start", {})
    end = event.get("end", {})
    if "date" in start:
        start_d = date.fromisoformat(start["date"])
        end_raw = end.get("date")
        if end_raw:
            end_inclusive = date.fromisoformat(end_raw) - timedelta(days=1)
            if end_inclusive > start_d:
                return f"{format_date_id(start_d)} s.d. {format_date_id(end_inclusive)}"
        return format_date_id(start_d)
    start_dt = start.get("dateTime", "")
    return start_dt


def _handle_calendar(args: argparse.Namespace) -> None:
    client = CalendarClient()
    cmd = args.calendar_command
    if cmd == "lists":
        items = client.list_calendars()
        for cal in items:
            primary = " (primary)" if cal.get("primary") else ""
            print(f"{cal['id']}\t{cal.get('summary', '')}{primary}")
    elif cmd == "list":
        cal = client.get_calendar_by_summary(args.calendar)
        if not cal:
            print(f"Calendar not found: {args.calendar}")
            sys.exit(1)
        events = client.list_events(
            cal["id"], time_min=args.time_from, max_results=args.limit
        )
        print(f"=== {cal['summary']} ({len(events)} events from {format_date_id(args.time_from)}) ===")
        for ev in events:
            when = _format_event_dates(ev)
            print(f"- {when} | {ev.get('summary', '')} [id: {ev['id']}]")
            desc = (ev.get("description") or "").strip()
            if desc:
                print(f"    {desc.splitlines()[0]}")
    elif cmd == "add":
        cal = client.get_or_create_calendar(args.calendar)
        ev = client.add_all_day_event(
            cal["id"],
            args.summary,
            start_date=args.start,
            end_date=args.end,
            description=args.desc,
        )
        print(f"Created in '{cal['summary']}': {_format_event_dates(ev)} | {ev.get('summary', '')} [id: {ev['id']}]")
    elif cmd == "delete":
        cal = client.get_calendar_by_summary(args.calendar)
        if not cal:
            print(f"Calendar not found: {args.calendar}")
            sys.exit(1)
        client.delete_event(cal["id"], args.event_id)
        print(f"Deleted event {args.event_id} from '{cal['summary']}'.")


def _lookup_pengajuan_row(
    pengajuan_id: str, data_dir: Path | None = None
) -> dict[str, str] | None:
    tsv_path = (data_dir or DATA_DIR) / "T_pengajuan_kerjasama.tsv"
    if not tsv_path.exists():
        return None
    target = pengajuan_id.strip()
    with tsv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            if (row.get("id") or "").strip() == target:
                return row
    return None


def _print_timeline_summary(
    pengajuan_id: str,
    entry: dict[str, Any],
    tanggal_pengajuan: str | None = None,
    show_wa: bool = False,
) -> None:
    payload = build_firestore_timeline(entry, tanggal_pengajuan=tanggal_pengajuan)
    start_disp = format_date_id(payload["tanggal_mulai"]) or "-"
    end_disp = format_date_id(payload["tanggal_selesai"]) or "-"
    total_hari = payload["total_hari"]
    hari_disp = f"{total_hari} hari" if total_hari is not None else "-"
    print(
        f"=== Timeline {pengajuan_id} ({entry.get('jenis_dokumen', 'PKS')}) ==="
    )
    print(
        f"Mulai: {start_disp} | Selesai: {end_disp} | Total: {hari_disp} | "
        f"Progres: {payload['completed_steps']}/{payload['total_steps']} | "
        f"Posisi: {payload['posisi_saat_ini'] or '-'}"
    )
    if entry.get("google_task_id"):
        print(f"Google Task ID: {entry['google_task_id']}")
    print()
    for step in payload["steps"]:
        s_start = format_date_id(step["tanggal_mulai"]) or "-"
        s_end = format_date_id(step["tanggal_selesai"]) or "-"
        s_days = f"{step['running_days']} hr" if step["running_days"] is not None else "-"
        print(
            f"{step['order']}. [{step['status']:<11}] {step['label']} "
            f"| {step['pelaksana']} | {s_start} -> {s_end} ({s_days})"
        )
    if show_wa:
        print("\n" + render_wa_checklist_from_timeline(payload))


def _handle_timeline(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir) if args.data_dir else None
    cmd = args.timeline_command
    if cmd == "init":
        row = _lookup_pengajuan_row(args.pengajuan_id, data_dir=data_dir)
        jenis = args.jenis or (row.get("jenis_dokumen") if row else None) or "PKS"
        start = args.start or (row.get("tanggal_pengajuan") if row else None) or None
        entry = init_timeline(
            args.pengajuan_id,
            jenis_dokumen=jenis,
            tanggal_pengajuan=start,
            google_task_id=args.task_id,
            data_dir=data_dir,
        )
        _print_timeline_summary(
            args.pengajuan_id,
            entry,
            tanggal_pengajuan=(row.get("tanggal_pengajuan") if row else None),
        )
    elif cmd == "set":
        skipped_val: bool | None = None
        if args.skip:
            skipped_val = True
        elif args.unskip:
            skipped_val = False
        try:
            entry, warnings = update_timeline_step(
                args.pengajuan_id,
                args.step,
                tanggal_mulai=args.start,
                tanggal_selesai=args.end,
                pelaksana=args.pelaksana,
                skipped=skipped_val,
                auto_chain=not args.no_chain,
                data_dir=data_dir,
            )
        except (KeyError, ValueError) as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            sys.exit(1)

        row = _lookup_pengajuan_row(args.pengajuan_id, data_dir=data_dir)
        _print_timeline_summary(
            args.pengajuan_id,
            entry,
            tanggal_pengajuan=(row.get("tanggal_pengajuan") if row else None),
        )
        if warnings:
            print("\n[KONFIRMASI / STEP TERLEWAT]")
            for w in warnings:
                print(f"- {w}")
        if args.sync:
            if entry.get("google_task_id"):
                synced_gt = sync_timeline_to_gtasks(args.pengajuan_id, data_dir=data_dir)
                if synced_gt:
                    print("\nGoogle Tasks WA checklist updated.")
            push_results = push_all_tables(
                data_dir=data_dir, tables=("T_pengajuan_kerjasama",)
            )
            _print_push_summary(push_results)
    elif cmd == "show":
        timelines = load_timelines(data_dir)
        entry = timelines.get(args.pengajuan_id)
        if not entry:
            print(
                f"Timeline not found for pengajuan '{args.pengajuan_id}'.",
                file=sys.stderr,
            )
            sys.exit(1)
        row = _lookup_pengajuan_row(args.pengajuan_id, data_dir=data_dir)
        _print_timeline_summary(
            args.pengajuan_id,
            entry,
            tanggal_pengajuan=(row.get("tanggal_pengajuan") if row else None),
            show_wa=args.wa,
        )
    elif cmd == "link":
        timelines = load_timelines(data_dir)
        if args.pengajuan_id not in timelines:
            row = _lookup_pengajuan_row(args.pengajuan_id, data_dir=data_dir)
            jenis = (row.get("jenis_dokumen") if row else None) or "PKS"
            start = (row.get("tanggal_pengajuan") if row else None) or None
            init_timeline(
                args.pengajuan_id,
                jenis_dokumen=jenis,
                tanggal_pengajuan=start,
                google_task_id=args.google_task_id,
                data_dir=data_dir,
            )
            timelines = load_timelines(data_dir)
        else:
            timelines[args.pengajuan_id]["google_task_id"] = args.google_task_id.strip()
            timelines[args.pengajuan_id]["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            save_timelines(timelines, data_dir)

        client = TasksClient()
        tl = client.get_tasklist_by_title(TASK_LIST_DRAFTING)
        if not tl:
            print(f"Task list not found: {TASK_LIST_DRAFTING}", file=sys.stderr)
            sys.exit(1)
        current = (
            client._service.tasks()
            .get(tasklist=tl["id"], task=args.google_task_id)
            .execute()
        )
        wa_block = render_wa_checklist_from_timeline(timelines[args.pengajuan_id])
        new_notes = replace_wa_checklist_in_notes(
            current.get("notes") or "",
            wa_block,
            ref_pengajuan=args.pengajuan_id,
        )
        client.update_task(tl["id"], args.google_task_id, notes=new_notes)
        print(
            f"Linked pengajuan '{args.pengajuan_id}' <-> Google Task '{args.google_task_id}' (notes updated)."
        )
    elif cmd == "sync":
        if args.from_gtasks:
            res = pull_gtasks_dates_to_timelines(data_dir=data_dir)
            print(
                f"Google Tasks -> timelines.json: {res['matched_tasks']} matched, "
                f"{len(res['updated_steps'])} step date(s) filled, "
                f"{len(res['updated_links'])} link(s) added."
            )
        if args.to_gtasks:
            timelines = load_timelines(data_dir)
            pushed_gt = 0
            for pid in timelines:
                if sync_timeline_to_gtasks(pid, data_dir=data_dir):
                    pushed_gt += 1
            print(f"timelines.json -> Google Tasks: {pushed_gt} task(s) updated.")
        push_results = push_all_tables(
            data_dir=data_dir,
            tables=("T_pengajuan_kerjasama",),
            force=args.force,
        )
        _print_push_summary(push_results)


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
    elif args.command == "laporkerma":
        _handle_laporkerma(args)
    elif args.command == "tasks":
        _handle_tasks(args)
    elif args.command == "timeline":
        _handle_timeline(args)
    elif args.command == "calendar":
        _handle_calendar(args)


if __name__ == "__main__":
    main()
