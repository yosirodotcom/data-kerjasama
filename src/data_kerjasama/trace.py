"""Cross-source lookup helpers for cooperation DB and SPKSe Google Drive."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

from data_kerjasama.checks import (
    find_mitra,
    find_person,
    get_mitra_history,
    load_tsv,
)
from data_kerjasama.config import DRIVE_SPKSE_2026_FOLDER_ID, DRIVE_SPKSE_FOLDER_ID
from data_kerjasama.drive_client import DriveClient

_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
_FOLDER_MIME = "application/vnd.google-apps.folder"
_PLACEHOLDER_RE = re.compile(r"^[\s._\-xX]+$")
_STOP_LABELS = {
    "nip/nik",
    "deskripsi kegiatan",
    "profil singkat",
    "maksud dan tujuan:",
}


def _search_terms(query: str, extra_terms: Sequence[str] = ()) -> list[str]:
    """Build deduplicated search terms from query, aliases, and >=3-char tokens."""
    candidates: list[str] = []
    if query.strip():
        candidates.append(query.strip())
    for term in extra_terms:
        if term.strip():
            candidates.append(term.strip())
    for source in (query, *extra_terms):
        for token in re.split(r"\s+", source.strip()):
            if len(token) >= 3:
                candidates.append(token)

    seen: set[str] = set()
    terms: list[str] = []
    for item in candidates:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            terms.append(item)
    return terms


def find_persons_flexible(
    query: str,
    extra_terms: Sequence[str] = (),
    data_dir: Path | None = None,
    limit: int = 20,
) -> list[dict[str, str]]:
    """Find persons via exact substring first, falling back to token/alias search."""
    direct = find_person(query, data_dir=data_dir, limit=limit)
    if direct:
        return direct

    results: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()
    for term in _search_terms(query, extra_terms):
        if len(term) < 3:
            continue
        for row in find_person(term, data_dir=data_dir, limit=limit):
            key = (row.get("person_id", ""), row.get("afiliasi_id", ""))
            if key not in seen_keys:
                seen_keys.add(key)
                results.append(row)
                if len(results) >= limit:
                    return results
    return results


def _add_role(
    role_map: dict[str, set[str]], pengajuan_id: str, role: str
) -> None:
    if pengajuan_id:
        role_map.setdefault(pengajuan_id, set()).add(role)


def get_person_history(
    person_ids: Sequence[str],
    afiliasi_ids: Sequence[str],
    data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Return all cooperation records linked to a person across all DB role columns."""
    p_set = {pid for pid in person_ids if pid}
    a_set = {aid for aid in afiliasi_ids if aid}
    if not p_set and not a_set:
        return []

    pengajuan = load_tsv("T_pengajuan_kerjasama", data_dir)
    dokumen = load_tsv("T_dokumen_kerjasama", data_dir)
    m_mitra = load_tsv("M_mitra_bekerjasama", data_dir)
    mitra = load_tsv("T_mitra", data_dir)
    kegiatan = load_tsv("T_kegiatan", data_dir)
    m_kegiatan = load_tsv("M_kegiatan", data_dir)
    m_unit = load_tsv("M_unit_pelaksana", data_dir)

    dok_to_peng: dict[str, str] = {
        row["id"]: row["ref_pengajuan_kerjasama"]
        for row in dokumen.select(["id", "ref_pengajuan_kerjasama"]).to_dicts()
        if row["id"] and row["ref_pengajuan_kerjasama"]
    }
    keg_to_pengs: dict[str, set[str]] = {}
    for row in m_kegiatan.select(["ref_dokumen_kerjasama", "ref_kegiatan"]).to_dicts():
        peng_id = dok_to_peng.get(row["ref_dokumen_kerjasama"], "")
        if peng_id and row["ref_kegiatan"]:
            keg_to_pengs.setdefault(row["ref_kegiatan"], set()).add(peng_id)

    role_map: dict[str, set[str]] = {}

    if a_set:
        for row in pengajuan.select(["id", "ref_inisiator"]).to_dicts():
            if row["ref_inisiator"] in a_set:
                _add_role(role_map, row["id"], "Inisiator")

        for row in m_mitra.select(
            ["ref_pengajuan_kerjasama", "ref_pic_mitra", "ref_penandatangan_mitra"]
        ).to_dicts():
            pid = row["ref_pengajuan_kerjasama"]
            if row["ref_pic_mitra"] in a_set:
                _add_role(role_map, pid, "PIC Mitra")
            if row["ref_penandatangan_mitra"] in a_set:
                _add_role(role_map, pid, "Penandatangan Mitra")

        for row in dokumen.select(["ref_pengajuan_kerjasama", "ref_penandatangan"]).to_dicts():
            if row["ref_penandatangan"] in a_set:
                _add_role(role_map, row["ref_pengajuan_kerjasama"], "Penandatangan Polnep")

        for row in kegiatan.select(["id", "ref_pic"]).to_dicts():
            if row["ref_pic"] in a_set:
                for pid in keg_to_pengs.get(row["id"], ()):
                    _add_role(role_map, pid, "PIC Kegiatan")

    if p_set:
        for row in m_unit.select(["ref_kegiatan", "ref_person", "jabatan"]).to_dicts():
            if row["ref_person"] in p_set:
                jabatan = row["jabatan"].strip()
                role = f"Tim Pelaksana ({jabatan})" if jabatan else "Tim Pelaksana"
                for pid in keg_to_pengs.get(row["ref_kegiatan"], ()):
                    _add_role(role_map, pid, role)

    if not role_map:
        return []

    mitra_name_by_id = {
        row["id"]: row["mitra"] for row in mitra.select(["id", "mitra"]).to_dicts()
    }
    mitras_by_peng: dict[str, list[str]] = {}
    for row in m_mitra.select(["ref_pengajuan_kerjasama", "ref_mitra"]).to_dicts():
        pid = row["ref_pengajuan_kerjasama"]
        if pid not in role_map:
            continue
        m_name = mitra_name_by_id.get(row["ref_mitra"], row["ref_mitra"])
        if m_name and m_name not in mitras_by_peng.setdefault(pid, []):
            mitras_by_peng[pid].append(m_name)

    dok_by_peng = {
        row["ref_pengajuan_kerjasama"]: row
        for row in dokumen.select(
            [
                "id",
                "ref_pengajuan_kerjasama",
                "nomor_dokumen",
                "tanggal_mulai",
                "tanggal_berakhir",
            ]
        ).to_dicts()
    }
    peng_by_id = {
        row["id"]: row
        for row in pengajuan.select(
            ["id", "tanggal_pengajuan", "status_pengajuan", "jenis_dokumen", "tentang"]
        ).to_dicts()
        if row["id"] in role_map
    }

    records: list[dict[str, Any]] = []
    for pid, roles in role_map.items():
        p_row = peng_by_id.get(pid, {})
        d_row = dok_by_peng.get(pid, {})
        records.append(
            {
                "pengajuan_id": pid,
                "dokumen_id": d_row.get("id", ""),
                "mitra_names": mitras_by_peng.get(pid, []),
                "roles": sorted(roles),
                "jenis_dokumen": p_row.get("jenis_dokumen", ""),
                "status_pengajuan": p_row.get("status_pengajuan", ""),
                "nomor_dokumen": d_row.get("nomor_dokumen", ""),
                "tanggal_pengajuan": p_row.get("tanggal_pengajuan", ""),
                "tanggal_mulai": d_row.get("tanggal_mulai", ""),
                "tanggal_berakhir": d_row.get("tanggal_berakhir", ""),
                "tentang": p_row.get("tentang", ""),
            }
        )

    records.sort(key=lambda r: r["tanggal_pengajuan"] or "", reverse=True)
    return records


def _extract_spkse_field(lines: list[str], label: str) -> str:
    """Extract the value for a table-style or inline-colon field in SPKSe plain text."""
    target = label.lower()
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        lowered = stripped.lower()
        if lowered != target and not (
            lowered.startswith(target) and lowered[len(target) : len(target) + 1] in (":", " ")
        ):
            continue

        if ":" in stripped:
            after_colon = stripped.split(":", 1)[1].strip()
            if after_colon:
                return after_colon

        for lookahead in lines[idx + 1 : idx + 7]:
            val = lookahead.strip()
            if not val or val == ":":
                continue
            if val.lower() in _STOP_LABELS:
                return ""
            return val
    return ""


def _is_placeholder(value: str) -> bool:
    cleaned = value.strip()
    if not cleaned:
        return True
    if _PLACEHOLDER_RE.match(cleaned):
        return True
    return cleaned.lower() in {"(nama mitra)", "nama mitra"}


def inspect_spkse_doc(
    drive_client: DriveClient, file_id: str, query_terms: Sequence[str]
) -> dict[str, Any]:
    """Export a Google Doc SPKSe file and extract key metadata and blank-template status."""
    raw_bytes = (
        drive_client._service.files()
        .export(fileId=file_id, mimeType="text/plain")
        .execute()
    )
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()

    pemohon = _extract_spkse_field(lines, "Nama Lengkap (tanpa gelar)")
    nama_mitra = _extract_spkse_field(lines, "Nama Mitra")
    nama_kegiatan = _extract_spkse_field(lines, "Nama Kegiatan/Tema")
    is_blank = _is_placeholder(pemohon) or _is_placeholder(nama_mitra)

    if is_blank:
        role_hint = "Template kosong"
    elif any(t.lower() in pemohon.lower() for t in query_terms if len(t) >= 3):
        role_hint = "Pemohon"
    else:
        role_hint = "Tim Pelaksana / Disebut di isi"

    return {
        "pemohon": "" if _is_placeholder(pemohon) else pemohon,
        "nama_mitra": "" if _is_placeholder(nama_mitra) else nama_mitra,
        "nama_kegiatan": "" if _is_placeholder(nama_kegiatan) else nama_kegiatan,
        "is_blank_template": is_blank,
        "role_hint": role_hint,
    }


def search_spkse_summary(
    terms: Sequence[str], limit: int = 20, inspect_limit: int = 5
) -> list[dict[str, Any]]:
    """Search SPKSe Drive folders by fullText and inspect top matching Google Docs."""
    drive_client = DriveClient()
    root_items = drive_client.list_files(folder_id=DRIVE_SPKSE_FOLDER_ID, page_size=100)

    folder_ids: list[str] = [DRIVE_SPKSE_FOLDER_ID, DRIVE_SPKSE_2026_FOLDER_ID]
    for item in root_items:
        if item.get("mimeType") != _FOLDER_MIME:
            continue
        if (item.get("name") or "").strip().lower() == "bin":
            continue
        fid = item.get("id")
        if fid and fid not in folder_ids:
            folder_ids.append(fid)

    matches = drive_client.search_fulltext(terms, folder_ids=folder_ids, page_size=limit)
    inspected = 0
    results: list[dict[str, Any]] = []
    for item in matches:
        entry = dict(item)
        if item.get("mimeType") == _GOOGLE_DOC_MIME and inspected < inspect_limit:
            try:
                entry["inspection"] = inspect_spkse_doc(
                    drive_client, item["id"], terms
                )
            except Exception as exc:
                entry["inspection_error"] = str(exc)
            inspected += 1
        results.append(entry)
    return results


def trace_entity(
    query: str,
    extra_terms: Sequence[str] = (),
    data_dir: Path | None = None,
    include_spkse: bool = True,
    inspect_limit: int = 5,
) -> dict[str, Any]:
    """Run cross-source lookup across local cooperation DB and SPKSe Google Drive."""
    terms = _search_terms(query, extra_terms)
    persons = find_persons_flexible(query, extra_terms=extra_terms, data_dir=data_dir)
    person_ids = [p["person_id"] for p in persons if p.get("person_id")]
    afiliasi_ids = [p["afiliasi_id"] for p in persons if p.get("afiliasi_id")]
    person_history = get_person_history(person_ids, afiliasi_ids, data_dir=data_dir)

    mitra_matches = find_mitra(query, data_dir=data_dir, limit=10)
    mitra_histories = [
        {
            "mitra": m,
            "history": get_mitra_history(m["id"], data_dir=data_dir),
        }
        for m in mitra_matches
    ]

    spkse_matches: list[dict[str, Any]] = []
    if include_spkse:
        spkse_matches = search_spkse_summary(terms, inspect_limit=inspect_limit)

    return {
        "query": query,
        "terms": terms,
        "persons": persons,
        "person_history": person_history,
        "mitra_histories": mitra_histories,
        "spkse_matches": spkse_matches,
    }
