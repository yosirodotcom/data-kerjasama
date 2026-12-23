"""Scan unresolved SPKSe Google Docs comments (2026+) and sync to Google Tasks."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from googleapiclient.discovery import build

from data_kerjasama.config import DRIVE_SPKSE_FOLDER_ID
from data_kerjasama.google_auth import get_credentials
from data_kerjasama.tasks_client import (
    TASK_LIST_DRAFTING,
    TasksClient,
    format_wib_timestamp,
)

COMMENTS_HEADER = "Komentar SPKSe (Perlu Ditanggapi):"

_STOP_WORDS = {
    "spkse",
    "pks",
    "mou",
    "psm",
    "pkm",
    "ia",
    "kontrak",
    "magang",
    "penelitian",
    "bersama",
    "publikasi",
    "berkala",
    "jurnal",
    "rekrutmen",
    "rekurtmen",
    "lulusan",
    "alumni",
    "campus",
    "hiring",
    "jasa",
    "mitra",
    "uji",
    "kompetensi",
    "mahasiswa",
    "perpanjangan",
    "corporate",
    "surat",
    "permohonan",
    "kerja",
    "sama",
    "kerjasama",
    "psdku",
    "cab",
    "cabang",
    "pt",
    "cv",
    "dan",
    "di",
    "ke",
    "dari",
    "untuk",
    "yang",
    "polnep",
    "unit",
    "pic",
}


def find_spkse_year_folders(
    drive_service: Any, min_year: int = 2026
) -> list[dict[str, Any]]:
    """Return SPKSe subfolders whose name is a 4-digit year >= min_year."""
    resp = (
        drive_service.files()
        .list(
            q=(
                f"'{DRIVE_SPKSE_FOLDER_ID}' in parents "
                "and trashed = false "
                "and mimeType = 'application/vnd.google-apps.folder'"
            ),
            fields="files(id, name)",
            pageSize=100,
        )
        .execute()
    )
    year_folders: list[dict[str, Any]] = []
    for folder in resp.get("files", []):
        name = (folder.get("name") or "").strip()
        if re.fullmatch(r"\d{4}", name):
            year = int(name)
            if year >= min_year:
                year_folders.append({"id": folder["id"], "name": name, "year": year})
    year_folders.sort(key=lambda x: x["year"])
    return year_folders


def _truncate_single_line(text: str, limit: int = 160) -> str:
    single = re.sub(r"\s+", " ", (text or "").strip())
    if len(single) <= limit:
        return single
    return single[: limit - 3].rstrip() + "..."


def scan_pending_spkse_comments(
    min_year: int = 2026,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Scan SPKSe year folders (>= min_year) for unresolved comments awaiting reply.

    Returns (year_folders, pending_comments).
    """
    creds = get_credentials()
    svc = build("drive", "v3", credentials=creds)
    year_folders = find_spkse_year_folders(svc, min_year=min_year)
    pending: list[dict[str, Any]] = []

    for yf in year_folders:
        docs: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            resp = (
                svc.files()
                .list(
                    q=(
                        f"'{yf['id']}' in parents "
                        "and trashed = false "
                        "and mimeType = 'application/vnd.google-apps.document'"
                    ),
                    fields="nextPageToken, files(id, name, modifiedTime)",
                    orderBy="modifiedTime desc",
                    pageSize=100,
                    pageToken=page_token,
                )
                .execute()
            )
            docs.extend(resp.get("files", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        for doc in docs:
            c_resp = (
                svc.comments()
                .list(
                    fileId=doc["id"],
                    fields=(
                        "comments(id, author(displayName, me), content, "
                        "createdTime, resolved, "
                        "replies(author(displayName, me), content, createdTime))"
                    ),
                    includeDeleted=False,
                    pageSize=50,
                )
                .execute()
            )
            for comment in c_resp.get("comments", []):
                if comment.get("resolved"):
                    continue
                replies = comment.get("replies") or []
                latest = replies[-1] if replies else comment
                latest_author = latest.get("author") or {}
                if latest_author.get("me"):
                    continue
                raw_ts = latest.get("createdTime") or comment.get("createdTime") or ""
                if raw_ts:
                    dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    ts_wib = format_wib_timestamp(dt)
                else:
                    ts_wib = format_wib_timestamp()
                comment_id = comment["id"]
                pending.append(
                    {
                        "year": yf["year"],
                        "file_id": doc["id"],
                        "file_name": doc["name"],
                        "comment_id": comment_id,
                        "author": latest_author.get("displayName") or "Unknown",
                        "content": _truncate_single_line(latest.get("content") or ""),
                        "timestamp_wib": ts_wib,
                        "raw_ts": raw_ts,
                        "url": f"https://docs.google.com/document/d/{doc['id']}/edit?disco={comment_id}",
                    }
                )

    pending.sort(key=lambda x: x["raw_ts"], reverse=True)
    return year_folders, pending


def _tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").casefold())
    return {t for t in tokens if len(t) >= 3 and t not in _STOP_WORDS}


def match_doc_to_task(
    file_name: str, parent_tasks: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Match an SPKSe filename to a single Drafting Dokumen parent task."""
    doc_tokens = _tokenize(file_name)
    if not doc_tokens:
        return None

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for task in parent_tasks:
        title = task.get("title") or ""
        first_note_line = (task.get("notes") or "").splitlines()[:1]
        pic_line = first_note_line[0] if first_note_line else ""
        task_tokens = _tokenize(f"{title} {pic_line}")
        overlap = doc_tokens & task_tokens
        if not overlap:
            continue
        max_len = max(len(t) for t in overlap)
        scored.append((len(overlap), max_len, task))

    if not scored:
        return None

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best_count, best_max_len, best_task = scored[0]

    # Reject weak single short-token matches
    if best_count == 1 and best_max_len < 5:
        return None

    # Reject ambiguous ties
    if len(scored) > 1 and (scored[1][0], scored[1][1]) == (best_count, best_max_len):
        return None

    return best_task


def update_spkse_comments_section(
    notes: str, comments: list[dict[str, Any]]
) -> str:
    """Replace or strip the 'Komentar SPKSe (Perlu Ditanggapi):' block in task notes."""
    base = (notes or "").rstrip()
    pattern = re.compile(rf"\n*\s*{re.escape(COMMENTS_HEADER)}\n(?:[^\n]*\n?)*$", re.MULTILINE)
    cleaned = pattern.sub("", base).rstrip()
    if not comments:
        return cleaned

    lines = [COMMENTS_HEADER]
    for c in comments:
        lines.append(
            f'- [{c["timestamp_wib"]}] {c["author"]}: "{c["content"]}" ({c["url"]})'
        )
    block = "\n".join(lines)
    if not cleaned:
        return block
    return f"{cleaned}\n\n{block}"


def sync_spkse_comments_to_tasks(
    min_year: int = 2026, apply: bool = False
) -> dict[str, Any]:
    """Scan SPKSe comments and optionally sync them to Drafting Dokumen task notes."""
    year_folders, pending = scan_pending_spkse_comments(min_year=min_year)
    tasks_client = TasksClient()
    tl = tasks_client.get_tasklist_by_title(TASK_LIST_DRAFTING)
    if not tl:
        raise RuntimeError(f"Task list not found: {TASK_LIST_DRAFTING}")

    all_tasks = tasks_client.list_tasks(tl["id"], show_completed=True)
    parents = [t for t in all_tasks if not t.get("parent")]

    matched_by_task: dict[str, list[dict[str, Any]]] = {}
    task_by_id: dict[str, dict[str, Any]] = {t["id"]: t for t in parents}
    unmatched_by_file: dict[str, dict[str, Any]] = {}

    for c in pending:
        task = match_doc_to_task(c["file_name"], parents)
        if task:
            matched_by_task.setdefault(task["id"], []).append(c)
        else:
            bucket = unmatched_by_file.setdefault(
                c["file_id"],
                {
                    "file_id": c["file_id"],
                    "file_name": c["file_name"],
                    "year": c["year"],
                    "comments": [],
                },
            )
            bucket["comments"].append(c)

    matched_results: list[dict[str, Any]] = []
    for task_id, comments in matched_by_task.items():
        task = task_by_id[task_id]
        old_notes = task.get("notes") or ""
        new_notes = update_spkse_comments_section(old_notes, comments)
        updated = False
        if apply and new_notes != old_notes.rstrip():
            tasks_client.update_task(tl["id"], task_id, notes=new_notes)
            updated = True
        matched_results.append(
            {
                "task_id": task_id,
                "task_title": task.get("title") or "",
                "comments": comments,
                "updated": updated,
            }
        )

    cleared_tasks: list[str] = []
    if apply:
        for task in parents:
            if task["id"] in matched_by_task:
                continue
            old_notes = task.get("notes") or ""
            if COMMENTS_HEADER in old_notes:
                new_notes = update_spkse_comments_section(old_notes, [])
                if new_notes != old_notes.rstrip():
                    tasks_client.update_task(tl["id"], task["id"], notes=new_notes)
                    cleared_tasks.append(task.get("title") or "")

    return {
        "year_folders": year_folders,
        "total_pending": len(pending),
        "matched": matched_results,
        "unmatched": list(unmatched_by_file.values()),
        "cleared_tasks": cleared_tasks,
    }
