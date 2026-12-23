"""Diff-based sync from local TSV files to Cloud Firestore."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

import polars as pl

from data_kerjasama.config import DATA_DIR, DRIVE_T_MITRA_IMAGES_FOLDER_ID
from data_kerjasama.drive_client import DriveClient, parse_file_id
from data_kerjasama.firebase_client import batch_sync_collection, get_firestore_client
from data_kerjasama.schema import BOOL_COLUMNS, FLOAT_COLUMNS, INT_COLUMNS, SCHEMA_COLUMNS, TABLES
from data_kerjasama.timeline import build_firestore_timeline, load_timelines

_FIRESTORE_STATE_FILENAME = ".firestore_sync_state.json"
_MITRA_LOGO_PREFIX = "T_mitra_Images/"
_DRIVE_IMAGE_URL_TEMPLATE = "https://lh3.googleusercontent.com/d/{file_id}"


def _parse_int(raw: str) -> int | str:
    cleaned = raw.strip().replace(",", "").replace(".", "")
    try:
        return int(cleaned)
    except ValueError:
        return raw


def _parse_float(raw: str) -> float | str:
    cleaned = re.sub(r"[^\d,.\-]", "", raw.strip())
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return raw


def _parse_bool(raw: str) -> bool | str:
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    return raw


def _row_to_document(table_name: str, row: dict[str, str | None]) -> dict[str, Any]:
    """Convert a TSV string row dict into a typed Firestore document."""
    int_cols = set(INT_COLUMNS.get(table_name, ()))
    float_cols = set(FLOAT_COLUMNS.get(table_name, ()))
    bool_cols = set(BOOL_COLUMNS.get(table_name, ()))
    allowed_cols = set(SCHEMA_COLUMNS[table_name])

    doc: dict[str, Any] = {}
    for col, value in row.items():
        if col not in allowed_cols:
            continue
        if value is None or value == "":
            doc[col] = None
        elif col in int_cols:
            doc[col] = _parse_int(value)
        elif col in float_cols:
            doc[col] = _parse_float(value)
        elif col in bool_cols:
            doc[col] = _parse_bool(value)
        else:
            doc[col] = value
    return doc


def _hash_doc(doc: dict[str, Any]) -> str:
    """Compute a deterministic 16-char hash of a document payload."""
    payload = json.dumps(doc, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _load_state(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_state(path: Path, state: dict[str, dict[str, str]]) -> None:
    path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def _resolve_mitra_logo(logo: Any, logo_map: dict[str, str]) -> Any:
    """Resolve a T_mitra logo path (T_mitra_Images/<file>) to a lh3 Drive URL."""
    if not isinstance(logo, str) or not logo.startswith(_MITRA_LOGO_PREFIX):
        return logo
    filename = logo[len(_MITRA_LOGO_PREFIX) :]
    file_id = logo_map.get(filename)
    if not file_id:
        return logo
    return _DRIVE_IMAGE_URL_TEMPLATE.format(file_id=file_id)


def _pick_cover_file_id(media: list[dict[str, str]]) -> str | None:
    """Pick cover image file_id, preferring names starting with 'cover' or '00_'."""
    images = [m for m in media if m.get("type") == "image"]
    if not images:
        return None
    for img in images:
        if img["name"].lower().startswith(("cover", "00_")):
            return img["file_id"]
    return images[0]["file_id"]


def _resolve_kegiatan_media(
    doc_id: str,
    foto_kegiatan: Any,
    drive_client: DriveClient,
    cache: dict[str, list[dict[str, str]]],
) -> tuple[list[dict[str, str]], str | None]:
    """Scan a Drive folder URL from T_kegiatan.foto_kegiatan into media_kegiatan and cover_file_id."""
    if not isinstance(foto_kegiatan, str) or "/folders/" not in foto_kegiatan:
        return [], None
    folder_id = parse_file_id(foto_kegiatan)
    if folder_id not in cache:
        try:
            cache[folder_id] = drive_client.list_folder_media(folder_id)
        except Exception as exc:
            print(
                f"[WARN] T_kegiatan {doc_id}: gagal membaca folder Drive {folder_id} ({exc})",
                file=sys.stderr,
            )
            cache[folder_id] = []
    media = cache[folder_id]
    return media, _pick_cover_file_id(media)


def push_all_tables(
    data_dir: Path | None = None,
    tables: Sequence[str] | None = None,
    force: bool = False,
) -> list[dict[str, Any]]:
    """Push changed or deleted rows from local TSV files to Cloud Firestore."""
    target_dir = data_dir or DATA_DIR
    selected_tables = tuple(tables) if tables else TABLES
    unknown = [t for t in selected_tables if t not in TABLES]
    if unknown:
        raise ValueError(f"Unknown table(s): {unknown}")

    state_path = target_dir / _FIRESTORE_STATE_FILENAME
    state = _load_state(state_path)
    db = get_firestore_client()
    drive_client = (
        DriveClient()
        if any(t in selected_tables for t in ("T_mitra", "T_kegiatan"))
        else None
    )
    mitra_logo_map = (
        drive_client.list_folder_file_ids(DRIVE_T_MITRA_IMAGES_FOLDER_ID)
        if drive_client is not None and "T_mitra" in selected_tables
        else {}
    )
    kegiatan_media_cache: dict[str, list[dict[str, str]]] = {}
    timelines = (
        load_timelines(target_dir)
        if "T_pengajuan_kerjasama" in selected_tables
        else {}
    )

    summaries: list[dict[str, Any]] = []
    for table_name in selected_tables:
        tsv_path = target_dir / f"{table_name}.tsv"
        if not tsv_path.exists():
            raise FileNotFoundError(
                f"Local TSV not found: {tsv_path}. Run 'sheets pull' first."
            )

        df = pl.read_csv(tsv_path, separator="\t", infer_schema_length=0)
        prev_hashes = state.get(table_name, {})
        current_hashes: dict[str, str] = {}
        upserts: dict[str, dict[str, Any]] = {}
        empty_id = 0

        for row in df.iter_rows(named=True):
            doc_id = (row.get("id") or "").strip()
            if not doc_id:
                empty_id += 1
                continue

            doc = _row_to_document(table_name, row)
            if table_name == "T_pengajuan_kerjasama":
                if doc_id in timelines:
                    doc["timeline"] = build_firestore_timeline(
                        timelines[doc_id],
                        tanggal_pengajuan=doc.get("tanggal_pengajuan"),
                    )
                else:
                    doc["timeline"] = None
            if table_name == "T_mitra":
                doc["logo"] = _resolve_mitra_logo(doc.get("logo"), mitra_logo_map)
            if table_name == "T_kegiatan" and drive_client is not None:
                media, cover_id = _resolve_kegiatan_media(
                    doc_id, doc.get("foto_kegiatan"), drive_client, kegiatan_media_cache
                )
                doc["media_kegiatan"] = media
                doc["cover_file_id"] = cover_id
            doc_hash = _hash_doc(doc)
            current_hashes[doc_id] = doc_hash
            if force or prev_hashes.get(doc_id) != doc_hash:
                upserts[doc_id] = doc

        deletes = [doc_id for doc_id in prev_hashes if doc_id not in current_hashes]
        if upserts or deletes:
            batch_sync_collection(db, table_name, upserts, deletes)

        state[table_name] = current_hashes
        _save_state(state_path, state)

        total_valid = len(current_hashes)
        skipped = total_valid - len(upserts)
        summaries.append(
            {
                "table": table_name,
                "total": total_valid,
                "upserted": len(upserts),
                "deleted": len(deletes),
                "skipped": skipped,
                "empty_id": empty_id,
            }
        )

    return summaries
