"""Timeline state, gap detection, Firestore payload builder, and Google Tasks sync."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from data_kerjasama.config import DATA_DIR
from data_kerjasama.tasks_client import (
    TASK_LIST_DRAFTING,
    WIB,
    TasksClient,
    format_wa_checklist_block,
    replace_wa_checklist_in_notes,
)

TIMELINES_FILENAME = "timelines.json"


@dataclass(frozen=True)
class TimelineStepDef:
    order: int
    code: str
    label_template: str
    default_pelaksana: str
    sub_items: tuple[str, ...] = ()
    gtask_subtasks: tuple[str, ...] = ()
    pks_only: bool = False

    def format_label(self, jenis_dokumen: str) -> str:
        doc_type = (jenis_dokumen or "PKS").strip() or "PKS"
        return self.label_template.format(jenis=doc_type)


TIMELINE_STEPS: tuple[TimelineStepDef, ...] = (
    TimelineStepDef(
        order=1,
        code="spkse",
        label_template="Surat Permohonan Kerja Sama",
        default_pelaksana="PIC",
        gtask_subtasks=("Surat Permohonan Kerja Sama (SPKSe)",),
    ),
    TimelineStepDef(
        order=2,
        code="disposisi",
        label_template="Disposisi Surat ke Unit Kerja Sama",
        default_pelaksana="Unit Kerja Sama",
    ),
    TimelineStepDef(
        order=3,
        code="diskusi_reviu",
        label_template="Diskusi dan Reviu Draft {jenis}",
        default_pelaksana="PIC & Unit Kerja Sama",
        gtask_subtasks=("Drafting", "Draft Direviu PIC/Mitra"),
    ),
    TimelineStepDef(
        order=4,
        code="printing",
        label_template="Printing Dokumen",
        default_pelaksana="PIC",
    ),
    TimelineStepDef(
        order=5,
        code="ttd_mitra",
        label_template="Penandatanganan Dokumen (Pihak Mitra)",
        default_pelaksana="Mitra",
        sub_items=(
            "Membubuhkan meterai di kedua rangkap",
            "Paraf di kedua rangkap",
            "Penandatanganan",
            "Cap di setiap TTD",
        ),
        gtask_subtasks=("TTD Mitra",),
    ),
    TimelineStepDef(
        order=6,
        code="ttd_polnep",
        label_template="Dokumen Diserahkan ke Unit Kerja Sama",
        default_pelaksana="Unit Kerja Sama",
        sub_items=(
            "Paraf di kedua rangkap",
            "Penandatanganan",
            "Cap di setiap TTD",
        ),
        gtask_subtasks=("TTD Polnep",),
    ),
    TimelineStepDef(
        order=7,
        code="distribusi",
        label_template="Dokumen Diserahkan ke Mitra",
        default_pelaksana="Unit Kerja Sama",
        gtask_subtasks=("Distribusi Dokumen",),
    ),
    TimelineStepDef(
        order=8,
        code="survei",
        label_template="Survei",
        default_pelaksana="PIC / Mitra",
        gtask_subtasks=("Survey",),
        pks_only=True,
    ),
)


def get_timeline_step_defs(jenis_dokumen: str = "PKS") -> tuple[TimelineStepDef, ...]:
    """Return 8 steps for PKS, or 7 steps (without Survei) for non-PKS."""
    is_pks = "pks" in (jenis_dokumen or "").casefold()
    if is_pks:
        return TIMELINE_STEPS
    return tuple(s for s in TIMELINE_STEPS if not s.pks_only)


def _get_step_def(code: str, jenis_dokumen: str = "PKS") -> TimelineStepDef:
    for sdef in get_timeline_step_defs(jenis_dokumen):
        if sdef.code == code:
            return sdef
    raise ValueError(f"Unknown step code '{code}' for jenis '{jenis_dokumen}'.")


def resolve_step_code(step_key: str, jenis_dokumen: str = "PKS") -> str:
    """Resolve a numeric step order ('1'..'8') or step code to canonical code."""
    key = (step_key or "").strip().casefold()
    step_defs = get_timeline_step_defs(jenis_dokumen)
    if key.isdigit():
        num = int(key)
        for sdef in step_defs:
            if sdef.order == num:
                return sdef.code
        valid = ", ".join(f"{s.order}:{s.code}" for s in step_defs)
        raise ValueError(
            f"Step number {num} is invalid for jenis '{jenis_dokumen}'. Valid: {valid}"
        )
    for sdef in step_defs:
        if sdef.code.casefold() == key:
            return sdef.code
    valid = ", ".join(f"{s.order}:{s.code}" for s in step_defs)
    raise ValueError(
        f"Unknown step '{step_key}' for jenis '{jenis_dokumen}'. Valid: {valid}"
    )


def _validate_iso_date(value: str) -> str:
    """Validate and return an ISO YYYY-MM-DD date string."""
    cleaned = value.strip()
    if not cleaned:
        return ""
    return date.fromisoformat(cleaned).isoformat()


def _parse_iso_date(value: str | None) -> date | None:
    if not value or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _rfc3339_to_wib_date(rfc_ts: str | None) -> str | None:
    if not rfc_ts or not rfc_ts.strip():
        return None
    raw = rfc_ts.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.date().isoformat()
        return dt.astimezone(WIB).date().isoformat()
    except ValueError:
        return None


def _timelines_path(data_dir: Path | None = None) -> Path:
    return (data_dir or DATA_DIR) / TIMELINES_FILENAME


def load_timelines(data_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load timelines.json from data_dir (returns empty dict if missing)."""
    path = _timelines_path(data_dir)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_timelines(
    timelines: dict[str, dict[str, Any]],
    data_dir: Path | None = None,
) -> Path:
    """Persist timelines.json cleanly with UTF-8 encoding."""
    path = _timelines_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(timelines, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    return path


def _default_steps_map(jenis_dokumen: str) -> dict[str, dict[str, Any]]:
    return {
        sdef.code: {
            "tanggal_mulai": None,
            "tanggal_selesai": None,
            "pelaksana": sdef.default_pelaksana,
            "skipped": False,
        }
        for sdef in get_timeline_step_defs(jenis_dokumen)
    }


def _normalize_entry(entry: dict[str, Any]) -> dict[str, Any]:
    jenis = (entry.get("jenis_dokumen") or "PKS").strip() or "PKS"
    steps = entry.setdefault("steps", {})
    for sdef in get_timeline_step_defs(jenis):
        if sdef.code not in steps:
            steps[sdef.code] = {
                "tanggal_mulai": None,
                "tanggal_selesai": None,
                "pelaksana": sdef.default_pelaksana,
                "skipped": False,
            }
        else:
            st = steps[sdef.code]
            st.setdefault("tanggal_mulai", None)
            st.setdefault("tanggal_selesai", None)
            st.setdefault("pelaksana", sdef.default_pelaksana)
            st.setdefault("skipped", False)
    entry["jenis_dokumen"] = jenis
    entry.setdefault("google_task_id", None)
    return entry


def init_timeline(
    pengajuan_id: str,
    jenis_dokumen: str = "PKS",
    tanggal_pengajuan: str | None = None,
    google_task_id: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Create a timeline entry if missing (idempotent) and return it."""
    pid = pengajuan_id.strip()
    if not pid:
        raise ValueError("pengajuan_id cannot be empty.")

    timelines = load_timelines(data_dir)
    if pid in timelines:
        entry = _normalize_entry(timelines[pid])
        if google_task_id and not entry.get("google_task_id"):
            entry["google_task_id"] = google_task_id.strip()
            save_timelines(timelines, data_dir)
        return entry

    jenis = (jenis_dokumen or "PKS").strip() or "PKS"
    steps = _default_steps_map(jenis)
    if tanggal_pengajuan:
        validated = _validate_iso_date(tanggal_pengajuan)
        if validated:
            steps["spkse"]["tanggal_mulai"] = validated

    entry: dict[str, Any] = {
        "jenis_dokumen": jenis,
        "google_task_id": google_task_id.strip() if google_task_id else None,
        "updated_at": datetime.now(WIB).isoformat(timespec="seconds"),
        "steps": steps,
    }
    timelines[pid] = entry
    save_timelines(timelines, data_dir)
    return entry


def detect_timeline_gaps(entry: dict[str, Any], target_order: int) -> list[str]:
    """Return warning messages for missing dates or skipped earlier steps."""
    jenis = entry.get("jenis_dokumen") or "PKS"
    steps = entry.get("steps") or {}
    warnings: list[str] = []

    for sdef in get_timeline_step_defs(jenis):
        st = steps.get(sdef.code) or {}
        if st.get("skipped"):
            continue
        start = (st.get("tanggal_mulai") or "").strip()
        end = (st.get("tanggal_selesai") or "").strip()
        label = sdef.format_label(jenis)

        if sdef.order < target_order:
            if not start and not end:
                warnings.append(
                    f"Step {sdef.order} ({label}) belum memiliki tanggal mulai maupun selesai — "
                    f"apakah terlewat diisi, atau memang tidak perlu (--skip)?"
                )
            elif start and not end:
                warnings.append(
                    f"Step {sdef.order} ({label}) sudah dimulai ({start}) tetapi belum memiliki tanggal selesai."
                )
        elif sdef.order == target_order:
            if end and not start:
                warnings.append(
                    f"Step {sdef.order} ({label}) memiliki tanggal selesai ({end}) tetapi tanggal mulainya masih kosong."
                )

    return warnings


def update_timeline_step(
    pengajuan_id: str,
    step_key: str,
    tanggal_mulai: str | None = None,
    tanggal_selesai: str | None = None,
    pelaksana: str | None = None,
    skipped: bool | None = None,
    auto_chain: bool = True,
    data_dir: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Update a single timeline step and return (updated_entry, gap_warnings)."""
    pid = pengajuan_id.strip()
    timelines = load_timelines(data_dir)
    if pid not in timelines:
        raise KeyError(
            f"Timeline not found for pengajuan '{pid}'. Run 'timeline init {pid}' first."
        )

    entry = _normalize_entry(timelines[pid])
    jenis = entry["jenis_dokumen"]
    code = resolve_step_code(step_key, jenis)
    sdef = _get_step_def(code, jenis)
    step = entry["steps"][code]

    if tanggal_mulai is not None:
        val = _validate_iso_date(tanggal_mulai)
        step["tanggal_mulai"] = val or None
    if tanggal_selesai is not None:
        val = _validate_iso_date(tanggal_selesai)
        step["tanggal_selesai"] = val or None
    if pelaksana is not None:
        pel = pelaksana.strip()
        if pel:
            step["pelaksana"] = pel
    if skipped is not None:
        step["skipped"] = bool(skipped)

    if auto_chain and code == "spkse" and step.get("tanggal_selesai"):
        disposisi = entry["steps"].get("disposisi")
        if disposisi is not None and not disposisi.get("tanggal_mulai"):
            disposisi["tanggal_mulai"] = step["tanggal_selesai"]

    entry["updated_at"] = datetime.now(WIB).isoformat(timespec="seconds")
    timelines[pid] = entry
    save_timelines(timelines, data_dir)

    warnings = detect_timeline_gaps(entry, sdef.order)
    return entry, warnings


def build_firestore_timeline(
    entry: dict[str, Any],
    tanggal_pengajuan: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Build emoji-free Cloud Firestore timeline payload from a local entry."""
    ref_today = today or datetime.now(WIB).date()
    jenis = (entry.get("jenis_dokumen") or "PKS").strip() or "PKS"
    raw_steps = entry.get("steps") or {}

    built_steps: list[dict[str, Any]] = []
    start_dates: list[date] = []
    if tanggal_pengajuan:
        tp = _parse_iso_date(tanggal_pengajuan)
        if tp:
            start_dates.append(tp)

    for sdef in get_timeline_step_defs(jenis):
        st = raw_steps.get(sdef.code) or {}
        skipped = bool(st.get("skipped", False))
        start_str = (st.get("tanggal_mulai") or "").strip() or None
        end_str = (st.get("tanggal_selesai") or "").strip() or None
        start_d = _parse_iso_date(start_str)
        end_d = _parse_iso_date(end_str)

        if skipped:
            status = "skipped"
            running_days: int | None = None
        elif end_str:
            status = "done"
            running_days = (
                max(0, (end_d - start_d).days) if (start_d and end_d) else None
            )
        elif start_str:
            status = "in_progress"
            running_days = max(0, (ref_today - start_d).days) if start_d else None
        else:
            status = "upcoming"
            running_days = None

        if not skipped and start_d:
            start_dates.append(start_d)

        built_steps.append(
            {
                "order": sdef.order,
                "code": sdef.code,
                "label": sdef.format_label(jenis),
                "pelaksana": (st.get("pelaksana") or sdef.default_pelaksana).strip(),
                "status": status,
                "tanggal_mulai": start_str,
                "tanggal_selesai": end_str,
                "running_days": running_days,
                "sub_items": list(sdef.sub_items),
            }
        )

    active_steps = [s for s in built_steps if s["status"] != "skipped"]
    completed_steps = [s for s in active_steps if s["status"] == "done"]
    in_progress_steps = [s for s in active_steps if s["status"] == "in_progress"]
    upcoming_steps = [s for s in active_steps if s["status"] == "upcoming"]

    overall_start_d = min(start_dates) if start_dates else None
    overall_start_str = overall_start_d.isoformat() if overall_start_d else None

    if active_steps and len(completed_steps) == len(active_steps):
        end_dates = [
            d
            for s in completed_steps
            if (d := _parse_iso_date(s["tanggal_selesai"])) is not None
        ]
        overall_end_d = max(end_dates) if end_dates else None
        overall_end_str = overall_end_d.isoformat() if overall_end_d else None
        total_hari = (
            max(0, (overall_end_d - overall_start_d).days)
            if (overall_start_d and overall_end_d)
            else None
        )
        posisi_saat_ini = "Selesai"
    else:
        overall_end_str = None
        total_hari = (
            max(0, (ref_today - overall_start_d).days) if overall_start_d else None
        )
        if in_progress_steps:
            posisi_saat_ini = ", ".join(s["label"] for s in in_progress_steps)
        elif upcoming_steps:
            posisi_saat_ini = upcoming_steps[0]["label"]
        else:
            posisi_saat_ini = None

    return {
        "tanggal_mulai": overall_start_str,
        "tanggal_selesai": overall_end_str,
        "total_hari": total_hari,
        "posisi_saat_ini": posisi_saat_ini,
        "completed_steps": len(completed_steps),
        "total_steps": len(active_steps),
        "updated_at": entry.get("updated_at") or datetime.now(WIB).isoformat(timespec="seconds"),
        "steps": built_steps,
    }


def render_wa_checklist_from_timeline(
    timeline_or_entry: dict[str, Any],
    tanggal_pengajuan: str | None = None,
    today: date | None = None,
) -> str:
    """Render the WA-copyable 8-step (or 7-step) checklist block from a timeline."""
    if "steps" in timeline_or_entry and isinstance(timeline_or_entry["steps"], list):
        steps = timeline_or_entry["steps"]
    else:
        payload = build_firestore_timeline(
            timeline_or_entry,
            tanggal_pengajuan=tanggal_pengajuan,
            today=today,
        )
        steps = payload["steps"]
    return format_wa_checklist_block(steps)


def extract_ref_pengajuan_from_notes(notes: str) -> str | None:
    """Extract 'Ref Pengajuan: <id>' from Google Tasks notes."""
    match = re.search(
        r"^Ref Pengajuan:\s*([A-Za-z0-9_-]+)\s*$",
        notes or "",
        flags=re.MULTILINE,
    )
    return match.group(1).strip() if match else None


def pull_gtasks_dates_to_timelines(
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Backfill empty tanggal_selesai in timelines.json from completed Google Tasks subtasks."""
    client = TasksClient()
    tl = client.get_tasklist_by_title(TASK_LIST_DRAFTING)
    if not tl:
        raise RuntimeError(f"Task list '{TASK_LIST_DRAFTING}' not found in Google Tasks.")

    all_tasks = client.list_tasks(tl["id"], show_completed=True)
    parents: list[dict[str, Any]] = []
    subs_by_parent: dict[str, dict[str, dict[str, Any]]] = {}
    for task in all_tasks:
        pid = task.get("parent")
        if pid:
            subs_by_parent.setdefault(pid, {})[task.get("title", "").strip()] = task
        else:
            parents.append(task)

    timelines = load_timelines(data_dir)
    task_id_to_pid: dict[str, str] = {
        entry["google_task_id"]: pengajuan_id
        for pengajuan_id, entry in timelines.items()
        if entry.get("google_task_id")
    }

    updated_steps: list[tuple[str, str, str]] = []
    updated_links: list[tuple[str, str]] = []
    matched_tasks = 0
    unmatched_tasks: list[str] = []
    dirty = False

    for parent in parents:
        task_id = parent["id"]
        notes = parent.get("notes") or ""
        ref_id = extract_ref_pengajuan_from_notes(notes)
        pengajuan_id = (
            ref_id
            if (ref_id and ref_id in timelines)
            else task_id_to_pid.get(task_id)
        )
        if not pengajuan_id or pengajuan_id not in timelines:
            unmatched_tasks.append(parent.get("title", task_id))
            continue

        matched_tasks += 1
        entry = _normalize_entry(timelines[pengajuan_id])
        if not entry.get("google_task_id"):
            entry["google_task_id"] = task_id
            updated_links.append((pengajuan_id, task_id))
            dirty = True

        subs = subs_by_parent.get(task_id, {})
        jenis = entry["jenis_dokumen"]
        for sdef in get_timeline_step_defs(jenis):
            if not sdef.gtask_subtasks:
                continue
            step = entry["steps"][sdef.code]
            if step.get("skipped"):
                continue

            if sdef.code == "diskusi_reviu":
                draft_task = subs.get("Drafting")
                if (
                    draft_task
                    and draft_task.get("status") == "completed"
                    and not step.get("tanggal_mulai")
                ):
                    start_dt = _rfc3339_to_wib_date(draft_task.get("completed"))
                    if start_dt:
                        step["tanggal_mulai"] = start_dt
                        updated_steps.append((pengajuan_id, f"{sdef.code}.start", start_dt))
                        dirty = True
                reviu_task = subs.get("Draft Direviu PIC/Mitra")
                if (
                    reviu_task
                    and reviu_task.get("status") == "completed"
                    and not step.get("tanggal_selesai")
                ):
                    end_dt = _rfc3339_to_wib_date(reviu_task.get("completed"))
                    if end_dt:
                        step["tanggal_selesai"] = end_dt
                        updated_steps.append((pengajuan_id, f"{sdef.code}.end", end_dt))
                        dirty = True
                continue

            if step.get("tanggal_selesai"):
                continue
            for sub_title in sdef.gtask_subtasks:
                sub = subs.get(sub_title)
                if sub and sub.get("status") == "completed":
                    end_dt = _rfc3339_to_wib_date(sub.get("completed"))
                    if end_dt:
                        step["tanggal_selesai"] = end_dt
                        updated_steps.append((pengajuan_id, f"{sdef.code}.end", end_dt))
                        dirty = True
                        if sdef.code == "spkse":
                            disp = entry["steps"].get("disposisi")
                            if disp is not None and not disp.get("tanggal_mulai"):
                                disp["tanggal_mulai"] = end_dt
                                updated_steps.append(
                                    (pengajuan_id, "disposisi.start", end_dt)
                                )
                        break

    if dirty:
        now_ts = datetime.now(WIB).isoformat(timespec="seconds")
        updated_pids = {pid for pid, _, _ in updated_steps} | {
            pid for pid, _ in updated_links
        }
        for pid in updated_pids:
            if pid in timelines:
                timelines[pid]["updated_at"] = now_ts
        save_timelines(timelines, data_dir)

    return {
        "matched_tasks": matched_tasks,
        "updated_steps": updated_steps,
        "updated_links": updated_links,
        "unmatched_tasks": unmatched_tasks,
    }


def sync_timeline_to_gtasks(
    pengajuan_id: str,
    data_dir: Path | None = None,
) -> bool:
    """Update the WA checklist block (and Ref Pengajuan) in the linked Google Task."""
    pid = pengajuan_id.strip()
    timelines = load_timelines(data_dir)
    entry = timelines.get(pid)
    if not entry or not entry.get("google_task_id"):
        return False

    client = TasksClient()
    tl = client.get_tasklist_by_title(TASK_LIST_DRAFTING)
    if not tl:
        raise RuntimeError(f"Task list '{TASK_LIST_DRAFTING}' not found in Google Tasks.")

    task_id = entry["google_task_id"]
    current = (
        client._service.tasks().get(tasklist=tl["id"], task=task_id).execute()
    )
    wa_block = render_wa_checklist_from_timeline(entry)
    new_notes = replace_wa_checklist_in_notes(
        current.get("notes") or "",
        wa_block,
        ref_pengajuan=pid,
    )
    client.update_task(tl["id"], task_id, notes=new_notes)
    return True
