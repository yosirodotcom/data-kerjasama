"""Google Tasks v1 API client."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from googleapiclient.discovery import build

from data_kerjasama.dates import format_date_id
from data_kerjasama.google_auth import get_credentials

WIB = timezone(timedelta(hours=7))

TASK_LIST_RUTIN = "Task Rutin"
TASK_LIST_DRAFTING = "Drafting Dokumen"
TASK_LIST_PENAWARAN = "Penawaran Kerja Sama"

DRAFTING_SUBTASKS_NON_PKS: tuple[str, ...] = (
    "Surat Permohonan Kerja Sama (SPKSe)",
    "Data Mitra Lengkap",
    "Drafting",
    "Draft Direviu PIC/Mitra",
    "TTD Mitra",
    "TTD Polnep",
    "Scan Dokumen",
    "Distribusi Dokumen",
    "Database (KSP App)",
    "LaporKerma",
)

PKS_ONLY_SUBTASKS: tuple[str, ...] = (
    "Laporan Kegiatan",
    "LaporKerma Kegiatan",
    "Survey",
)

DRAFTING_SUBTASKS: tuple[str, ...] = DRAFTING_SUBTASKS_NON_PKS + PKS_ONLY_SUBTASKS


def get_drafting_subtasks(jenis: str = "PKS") -> tuple[str, ...]:
    """Return 13 subtasks for PKS, or 10 subtasks (excluding Laporan/Survey) for non-PKS."""
    if "pks" in (jenis or "").casefold():
        return DRAFTING_SUBTASKS
    return DRAFTING_SUBTASKS_NON_PKS


def format_wib_timestamp(dt: datetime | None = None) -> str:
    """Format a datetime as 'dd-MMM-YYYY HH:MM WIB' in Indonesian."""
    now = (dt or datetime.now(WIB)).astimezone(WIB)
    return f"{format_date_id(now.date())} {now.strftime('%H:%M')} WIB"


def append_progress_log(
    existing_notes: str,
    message: str,
    timestamp: str | None = None,
    posisi_dokumen: str | None = None,
) -> str:
    """Append a timestamped entry to the 'Log Progres:' block of task notes."""
    ts = timestamp or format_wib_timestamp()
    entry = f"- [{ts}] {message.strip()}"
    notes = (existing_notes or "").rstrip()

    if posisi_dokumen is not None:
        pos_clean = posisi_dokumen.strip()
        lines = notes.splitlines()
        replaced = False
        for i, line in enumerate(lines):
            if line.strip().startswith("Posisi Dokumen:"):
                lines[i] = f"Posisi Dokumen: {pos_clean}" if pos_clean else ""
                replaced = True
                break
        if replaced:
            notes = "\n".join(line for line in lines if line != "" or True).rstrip()

    if "Log Progres:" in notes:
        return f"{notes}\n{entry}"

    parts: list[str] = []
    if notes:
        parts.extend([notes, "", "---"])
    if posisi_dokumen and posisi_dokumen.strip():
        parts.append(f"Posisi Dokumen: {posisi_dokumen.strip()}")
    parts.extend(["Log Progres:", entry])
    return "\n".join(parts)


def format_wa_checklist_block(steps: list[dict[str, Any]]) -> str:
    """Render the WA-copyable checklist block from normalized step dicts.

    Icon rules:
    - ✅: step status == 'done'
    - ⚠️: step not done ('in_progress' or 'upcoming') while a later step is 'done'
    - ⏳: step status == 'in_progress' (and no later step is 'done')
    - 🔲: step status == 'upcoming' (and no later step is 'done')
    Skipped steps are omitted.
    """
    active = [s for s in steps if s.get("status") != "skipped"]
    lines = ["*Daftar Checklist Permohonan Kerja Sama:*"]
    letters = "abcdefghijklmnopqrstuvwxyz"

    for idx, step in enumerate(active):
        status = step.get("status", "upcoming")
        has_later_done = any(
            later.get("status") == "done" for later in active[idx + 1 :]
        )
        if status == "done":
            icon = "✅"
        elif has_later_done:
            icon = "⚠️"
        elif status == "in_progress":
            icon = "⏳"
        else:
            icon = "🔲"

        order = step.get("order", idx + 1)
        lines.append(f"{icon} {order}. {step.get('label', '')}")
        for sub_idx, sub in enumerate(step.get("sub_items") or ()):
            letter = letters[sub_idx] if sub_idx < len(letters) else str(sub_idx + 1)
            lines.append(f"   {letter}. {sub}")

    return "\n".join(lines)


def replace_wa_checklist_in_notes(
    existing_notes: str,
    new_wa_block: str,
    ref_pengajuan: str | None = None,
) -> str:
    """Replace the WA checklist block above '---' while preserving header and footer metadata."""
    marker = "*Daftar Checklist Permohonan Kerja Sama:*"
    notes = (existing_notes or "").rstrip()

    sep_match = re.search(r"\n---\s*(\n|$)", notes)
    if sep_match:
        head = notes[: sep_match.start()].rstrip()
        tail = notes[sep_match.end() :].lstrip("\n")
    else:
        head = notes
        tail = ""

    marker_idx = head.find(marker)
    if marker_idx != -1:
        prefix = head[:marker_idx].rstrip()
        new_head = f"{prefix}\n\n{new_wa_block}" if prefix else new_wa_block
    elif head:
        new_head = f"{head}\n\n{new_wa_block}"
    else:
        new_head = new_wa_block

    ref_clean = (ref_pengajuan or "").strip()
    if ref_clean:
        if re.search(r"^Ref Pengajuan:\s*", tail, flags=re.MULTILINE):
            tail = re.sub(
                r"^Ref Pengajuan:\s*.*$",
                f"Ref Pengajuan: {ref_clean}",
                tail,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            tail = f"Ref Pengajuan: {ref_clean}\n{tail}".rstrip()

    if tail:
        return f"{new_head}\n\n---\n{tail}"
    if sep_match:
        return f"{new_head}\n\n---"
    return new_head


def build_drafting_notes(
    jenis: str = "PKS",
    inisiasi: str = "",
    pic_polnep: str = "",
    pic_mitra: str = "",
    completed_subtasks: set[str] | None = None,
    posisi_dokumen: str = "",
    log_entries: list[str] | None = None,
    ref_pengajuan: str = "",
) -> str:
    """Build WA-ready description with PIC header, 8-step checklist, and progress log."""
    done = completed_subtasks or set()
    doc_type = jenis.strip() or "PKS"
    is_pks = "pks" in doc_type.casefold()
    init_cf = inisiasi.strip().casefold()
    polnep = pic_polnep.strip()
    mitra = pic_mitra.strip()

    if init_cf == "mitra" or (not polnep and mitra):
        pic_line = f"PIC Mitra: {mitra or '-'}"
    else:
        pic_line = f"PIC Polnep: {polnep or '-'}"

    spkse = "Surat Permohonan Kerja Sama (SPKSe)" in done
    drafting = "Drafting" in done
    reviu = "Draft Direviu PIC/Mitra" in done
    ttd_mitra = "TTD Mitra" in done
    ttd_polnep = "TTD Polnep" in done
    distribusi = "Distribusi Dokumen" in done
    survei = "Survey" in done

    steps: list[dict[str, Any]] = [
        {
            "order": 1,
            "label": "Surat Permohonan Kerja Sama",
            "status": "done" if spkse else "upcoming",
            "sub_items": [],
        },
        {
            "order": 2,
            "label": "Disposisi Surat ke Unit Kerja Sama",
            "status": "done" if (drafting or reviu) else ("in_progress" if spkse else "upcoming"),
            "sub_items": [],
        },
        {
            "order": 3,
            "label": f"Diskusi dan Reviu Draft {doc_type}",
            "status": "done" if reviu else ("in_progress" if drafting else "upcoming"),
            "sub_items": [],
        },
        {
            "order": 4,
            "label": "Printing Dokumen",
            "status": "done" if ttd_mitra else ("in_progress" if reviu else "upcoming"),
            "sub_items": [],
        },
        {
            "order": 5,
            "label": "Penandatanganan Dokumen (Pihak Mitra)",
            "status": "done" if ttd_mitra else "upcoming",
            "sub_items": [
                "Membubuhkan meterai di kedua rangkap",
                "Paraf di kedua rangkap",
                "Penandatanganan",
                "Cap di setiap TTD",
            ],
        },
        {
            "order": 6,
            "label": "Dokumen Diserahkan ke Unit Kerja Sama",
            "status": "done" if ttd_polnep else ("in_progress" if ttd_mitra else "upcoming"),
            "sub_items": [
                "Paraf di kedua rangkap",
                "Penandatanganan",
                "Cap di setiap TTD",
            ],
        },
        {
            "order": 7,
            "label": "Dokumen Diserahkan ke Mitra",
            "status": "done" if distribusi else ("in_progress" if ttd_polnep else "upcoming"),
            "sub_items": [],
        },
    ]
    if is_pks:
        steps.append(
            {
                "order": 8,
                "label": "Survei",
                "status": "done" if survei else ("in_progress" if distribusi else "upcoming"),
                "sub_items": [],
            }
        )

    lines = [pic_line, "", format_wa_checklist_block(steps)]

    ref_clean = ref_pengajuan.strip()
    pos_clean = posisi_dokumen.strip()
    entries = [e.strip() for e in (log_entries or []) if e.strip()]
    if ref_clean or pos_clean or entries:
        lines.extend(["", "---"])
        if ref_clean:
            lines.append(f"Ref Pengajuan: {ref_clean}")
        if pos_clean:
            lines.append(f"Posisi Dokumen: {pos_clean}")
        if entries:
            lines.append("Log Progres:")
            for entry in entries:
                lines.append(entry if entry.startswith("- ") else f"- {entry}")

    return "\n".join(lines)


def _to_rfc3339_due(date_str: str | None) -> str | None:
    """Convert YYYY-MM-DD date string to Google Tasks RFC 3339 due timestamp."""
    if not date_str:
        return None
    cleaned = date_str.strip()
    if not cleaned:
        return None
    if "T" in cleaned:
        return cleaned
    return f"{cleaned}T00:00:00.000Z"


class TasksClient:
    """Thin wrapper around the Google Tasks v1 API."""

    def __init__(self) -> None:
        creds = get_credentials()
        self._service = build("tasks", "v1", credentials=creds)

    def list_tasklists(self) -> list[dict[str, Any]]:
        """Return all task lists for the authenticated user."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            resp = (
                self._service.tasklists()
                .list(maxResults=100, pageToken=page_token)
                .execute()
            )
            items.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def get_tasklist_by_title(self, title: str) -> dict[str, Any] | None:
        """Find a task list by title (case-insensitive)."""
        target = title.strip().casefold()
        for tl in self.list_tasklists():
            if tl.get("title", "").strip().casefold() == target:
                return tl
        return None

    def get_or_create_tasklist(self, title: str) -> dict[str, Any]:
        """Return an existing task list by title, or create it."""
        existing = self.get_tasklist_by_title(title)
        if existing:
            return existing
        return self._service.tasklists().insert(body={"title": title.strip()}).execute()

    def list_tasks(
        self, tasklist_id: str, show_completed: bool = False
    ) -> list[dict[str, Any]]:
        """List tasks in a task list with pagination."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            resp = (
                self._service.tasks()
                .list(
                    tasklist=tasklist_id,
                    maxResults=100,
                    showCompleted=show_completed,
                    showHidden=show_completed,
                    pageToken=page_token,
                )
                .execute()
            )
            items.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return items

    def add_task(
        self,
        tasklist_id: str,
        title: str,
        notes: str = "",
        due: str | None = None,
        parent: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Create a task (or subtask if parent is provided) in the given task list."""
        body: dict[str, Any] = {"title": title.strip()}
        if notes:
            body["notes"] = notes
        rfc_due = _to_rfc3339_due(due)
        if rfc_due:
            body["due"] = rfc_due
        if status:
            body["status"] = status
        kwargs: dict[str, Any] = {"tasklist": tasklist_id, "body": body}
        if parent:
            kwargs["parent"] = parent
        return self._service.tasks().insert(**kwargs).execute()

    def add_drafting_subtasks(
        self,
        tasklist_id: str,
        parent_id: str,
        completed_titles: set[str] | None = None,
        jenis: str = "PKS",
    ) -> list[dict[str, Any]]:
        """Insert standard Drafting Dokumen subtasks in chronological order.

        PKS gets all 13 subtasks; non-PKS (MoU, PSM, Kontrak, etc.) gets 10 subtasks
        without Laporan Kegiatan, LaporKerma Kegiatan, and Survey.
        Google Tasks inserts new subtasks at the top, so we insert in reverse order.
        """
        done = completed_titles or set()
        created: list[dict[str, Any]] = []
        for title in reversed(get_drafting_subtasks(jenis)):
            status = "completed" if title in done else "needsAction"
            created.append(
                self.add_task(
                    tasklist_id,
                    title=title,
                    parent=parent_id,
                    status=status,
                )
            )
        created.reverse()
        return created

    def update_task(
        self,
        tasklist_id: str,
        task_id: str,
        title: str | None = None,
        notes: str | None = None,
        due: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Patch fields on an existing task."""
        body: dict[str, Any] = {}
        if title is not None:
            body["title"] = title
        if notes is not None:
            body["notes"] = notes
        if due is not None:
            body["due"] = _to_rfc3339_due(due)
        if status is not None:
            body["status"] = status
            if status == "needsAction":
                body["completed"] = None
        return (
            self._service.tasks()
            .patch(tasklist=tasklist_id, task=task_id, body=body)
            .execute()
        )

    def delete_task(self, tasklist_id: str, task_id: str) -> None:
        """Delete a task or subtask from a task list."""
        self._service.tasks().delete(tasklist=tasklist_id, task=task_id).execute()

    def complete_task(self, tasklist_id: str, task_id: str) -> dict[str, Any]:
        """Mark a task as completed."""
        return self.update_task(tasklist_id, task_id, status="completed")

    def append_log(
        self,
        tasklist_id: str,
        task_id: str,
        message: str,
        posisi_dokumen: str | None = None,
    ) -> dict[str, Any]:
        """Append a timestamped WIB log entry to a task's notes."""
        current = (
            self._service.tasks()
            .get(tasklist=tasklist_id, task=task_id)
            .execute()
        )
        new_notes = append_progress_log(
            current.get("notes") or "",
            message=message,
            posisi_dokumen=posisi_dokumen,
        )
        return self.update_task(tasklist_id, task_id, notes=new_notes)
