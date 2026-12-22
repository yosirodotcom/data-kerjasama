"""Data preparation and status synchronization for LaporKerma automation."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from data_kerjasama.checks import load_tsv
from data_kerjasama.config import DATA_DIR, SHEETS_FOLDER_ID
from data_kerjasama.drive_client import DriveClient
from data_kerjasama.firestore_sync import push_all_tables
from data_kerjasama.google_auth import get_credentials
from data_kerjasama.schema import DATE_COLUMNS
from data_kerjasama.sheets_client import SheetsClient
from data_kerjasama.tsv_sync import discover_table_spreadsheets, pull_all_tables

_PENDING_STATUSES = {"BELUM", "", "FALSE", "0"}
_PRODI_PREFIX_RE = re.compile(r"^D[1-4]\s*-\s*", re.IGNORECASE)
_JURUSAN_PREFIX_RE = re.compile(r"^Jurusan\s+", re.IGNORECASE)


def _format_form_date(iso_str: str) -> str:
    """Convert ISO YYYY-MM-DD date string to DD-MM-YYYY for LaporKerma form inputs."""
    text = iso_str.strip()
    if not text:
        return ""
    try:
        parsed = date.fromisoformat(text[:10])
    except ValueError:
        return ""
    return f"{parsed.day:02d}-{parsed.month:02d}-{parsed.year}"


def _format_jurusan_name(jurusan: str) -> str:
    """Format a Jurusan name into LaporKerma Select2 search string."""
    base = _JURUSAN_PREFIX_RE.sub("", jurusan.strip()).strip()
    if base.isupper():
        base = base.title()
    return f"{base} (J)" if base else ""


def _format_unit_name(unit_row: dict[str, str]) -> str:
    """Format N_unit row into LaporKerma Select2 search string."""
    kategori = unit_row.get("kategori", "").strip()
    unit_name = unit_row.get("unit", "").strip()
    jurusan = unit_row.get("jurusan", "").strip()

    if kategori == "Jurusan":
        return _format_jurusan_name(unit_name or jurusan)
    if kategori == "Program Studi":
        return _PRODI_PREFIX_RE.sub("", unit_name).strip()
    return unit_name


def _format_unit_fallback(unit_row: dict[str, str]) -> str:
    """Return parent Jurusan Select2 search string as fallback for a Program Studi."""
    if unit_row.get("kategori", "").strip() == "Program Studi":
        return _format_jurusan_name(unit_row.get("jurusan", ""))
    return ""


def _index_by_id(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {row["id"]: row for row in rows if row.get("id")}


def _group_by_key(
    rows: list[dict[str, str]], key: str
) -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        k = row.get(key, "").strip()
        if k:
            grouped.setdefault(k, []).append(row)
    return grouped


def _resolve_afiliasi(
    afiliasi_id: str,
    afiliasi_by_id: dict[str, dict[str, str]],
    person_by_id: dict[str, dict[str, str]],
) -> tuple[str, str]:
    """Return (nama, jabatan) for an M_afiliasi_person ID."""
    afil = afiliasi_by_id.get(afiliasi_id.strip(), {})
    if not afil:
        return "", ""
    person = person_by_id.get(afil.get("ref_person", "").strip(), {})
    return person.get("nama", "").strip(), afil.get("jabatan", "").strip()


def _select_first_output(
    kegiatan_ids: list[str],
    outputs_by_kegiatan: dict[str, list[dict[str, str]]],
) -> tuple[str, str, str]:
    """Select first T_output triplet (keterangan/output, jumlah, satuan) across activities."""
    candidates: list[dict[str, str]] = []
    for keg_id in kegiatan_ids:
        candidates.extend(outputs_by_kegiatan.get(keg_id, []))
    if not candidates:
        return "", "", ""

    priority = [
        c
        for c in candidates
        if c.get("output", "").strip().lower() in {"karya ilmiah", "karya terapan"}
    ]
    if priority:
        chosen = priority[0]
    else:
        with_ket = [c for c in candidates if c.get("keterangan", "").strip()]
        chosen = with_ket[0] if with_ket else candidates[0]
    luaran_text = (
        chosen.get("keterangan", "").strip() or chosen.get("output", "").strip()
    )
    return (
        luaran_text,
        chosen.get("jumlah", "").strip(),
        chosen.get("satuan", "").strip(),
    )


def _build_judul_kerjasama(judul: str, mitra_display: str, tentang: str) -> str:
    """Build LaporKerma cooperation title matching autolaporkerma formatting."""
    title_cased = " ".join(w.capitalize() for w in judul.split(" ") if w)
    parts = [p for p in (title_cased, f"antara POLNEP dan {mitra_display}" if mitra_display else "") if p]
    base = " ".join(parts)
    tentang_clean = tentang.strip()
    if tentang_clean:
        return f"{base} tentang {tentang_clean}" if base else tentang_clean
    return base


def _compute_active_status(tanggal_berakhir_iso: str, today: date) -> str:
    text = tanggal_berakhir_iso.strip()
    if not text:
        return "Tidak Aktif"
    try:
        end_dt = date.fromisoformat(text[:10])
    except ValueError:
        return "Tidak Aktif"
    return "Aktif" if end_dt >= today else "Tidak Aktif"


def _row_matches_filter(
    row: dict[str, str],
    *,
    include_all: bool,
    include_empty: bool,
    min_year: int | None,
) -> bool:
    if include_all:
        return True
    status = row.get("status_laporkerma", "").strip().upper()
    if include_empty:
        if status not in _PENDING_STATUSES:
            return False
        if min_year is not None:
            tgl_pen = row.get("tanggal_penetapan", "").strip()
            if not tgl_pen or tgl_pen < f"{min_year}-01-01":
                return False
        return True
    return status == "BELUM"


def load_laporkerma_records(
    data_dir: Path | None = None,
    *,
    include_all: bool = False,
    include_empty: bool = False,
    min_year: int | None = None,
) -> list[dict[str, Any]]:
    """Load and join 16-table cooperation data from local TSVs using Polars."""
    base_dir = data_dir or DATA_DIR
    tdk_rows = load_tsv("T_dokumen_kerjasama", base_dir).to_dicts()
    tpk_by_id = _index_by_id(load_tsv("T_pengajuan_kerjasama", base_dir).to_dicts())
    person_by_id = _index_by_id(load_tsv("T_person", base_dir).to_dicts())
    afiliasi_by_id = _index_by_id(load_tsv("M_afiliasi_person", base_dir).to_dicts())
    kat_mitra_by_id = {
        r["id"]: r.get("kategori_mitra", "").strip()
        for r in load_tsv("N_kategori_mitra", base_dir).to_dicts()
        if r.get("id")
    }
    mitra_by_id = _index_by_id(load_tsv("T_mitra", base_dir).to_dicts())
    unit_by_id = _index_by_id(load_tsv("N_unit", base_dir).to_dicts())
    ruang_lingkup_by_id = {
        r["id"]: r.get("ruang_lingkup", "").strip()
        for r in load_tsv("N_ruang_lingkup", base_dir).to_dicts()
        if r.get("id")
    }
    mmb_by_pengajuan = _group_by_key(
        load_tsv("M_mitra_bekerjasama", base_dir).to_dicts(),
        "ref_pengajuan_kerjasama",
    )
    mkeg_by_doc = _group_by_key(
        load_tsv("M_kegiatan", base_dir).to_dicts(),
        "ref_dokumen_kerjasama",
    )
    kegiatan_by_id = _index_by_id(load_tsv("T_kegiatan", base_dir).to_dicts())
    outputs_by_kegiatan = _group_by_key(
        load_tsv("T_output", base_dir).to_dicts(), "ref_kegiatan"
    )
    units_by_kegiatan = _group_by_key(
        load_tsv("M_unit_pelaksana", base_dir).to_dicts(), "ref_kegiatan"
    )

    doc_nomor_by_id = {
        r["id"]: r.get("nomor_dokumen", "").strip()
        for r in tdk_rows
        if r.get("id")
    }

    today = date.today()
    records: list[dict[str, Any]] = []

    for dok in tdk_rows:
        if not _row_matches_filter(
            dok,
            include_all=include_all,
            include_empty=include_empty,
            min_year=min_year,
        ):
            continue

        doc_id = dok.get("id", "").strip()
        ref_pengajuan = dok.get("ref_pengajuan_kerjasama", "").strip()
        tpk = tpk_by_id.get(ref_pengajuan, {})

        mitra_list: list[dict[str, str]] = []
        for mmb in mmb_by_pengajuan.get(ref_pengajuan, []):
            m_id = mmb.get("ref_mitra", "").strip()
            m_row = mitra_by_id.get(m_id, {})
            ttd_nama, ttd_jabatan = _resolve_afiliasi(
                mmb.get("ref_penandatangan_mitra", ""), afiliasi_by_id, person_by_id
            )
            pic_nama, pic_jabatan = _resolve_afiliasi(
                mmb.get("ref_pic_mitra", ""), afiliasi_by_id, person_by_id
            )
            if not pic_nama:
                pic_nama = ttd_nama
                pic_jabatan = ttd_jabatan
            elif not pic_jabatan and pic_nama == ttd_nama:
                pic_jabatan = ttd_jabatan
            kat_id = m_row.get("kategori_mitra", "").strip()
            mitra_list.append(
                {
                    "id": m_id,
                    "nama": m_row.get("mitra", "").strip(),
                    "klasifikasi": kat_mitra_by_id.get(kat_id, kat_id),
                    "alamat": m_row.get("alamat", "").strip(),
                    "negara": m_row.get("negara_mitra", "").strip(),
                    "telepon": m_row.get("telepon", "").strip(),
                    "website": m_row.get("website", "").strip(),
                    "ttd_nama": ttd_nama,
                    "ttd_jabatan": ttd_jabatan,
                    "pic_nama": pic_nama,
                    "pic_jabatan": pic_jabatan,
                }
            )

        mitra_display = ", ".join(m["nama"] for m in mitra_list if m["nama"])
        kegiatan_ids = [
            m.get("ref_kegiatan", "").strip()
            for m in mkeg_by_doc.get(doc_id, [])
            if m.get("ref_kegiatan", "").strip()
        ]
        keg_list = [kegiatan_by_id[kid] for kid in kegiatan_ids if kid in kegiatan_by_id]
        primary_keg = keg_list[0] if keg_list else {}

        unit_names: list[str] = []
        unit_fallbacks: dict[str, str] = {}
        seen_units: set[str] = set()
        for kid in kegiatan_ids:
            for mup in units_by_kegiatan.get(kid, []):
                u_row = unit_by_id.get(mup.get("ref_unit", "").strip())
                if not u_row:
                    continue
                formatted = _format_unit_name(u_row)
                if formatted and formatted not in seen_units:
                    seen_units.add(formatted)
                    unit_names.append(formatted)
                    fb = _format_unit_fallback(u_row)
                    if fb:
                        unit_fallbacks[formatted] = fb

        if not unit_names:
            fallback_unit_id = tpk.get("ref_unit_polnep", "").strip()
            if fallback_unit_id in unit_by_id:
                u_row = unit_by_id[fallback_unit_id]
                formatted = _format_unit_name(u_row)
                if formatted:
                    unit_names.append(formatted)
                    fb = _format_unit_fallback(u_row)
                    if fb:
                        unit_fallbacks[formatted] = fb

        ttd_polnep_nama, ttd_polnep_jab = _resolve_afiliasi(
            dok.get("ref_penandatangan", ""), afiliasi_by_id, person_by_id
        )
        pic_polnep_nama, pic_polnep_jab = _resolve_afiliasi(
            tpk.get("ref_inisiator", ""), afiliasi_by_id, person_by_id
        )
        if not pic_polnep_nama and primary_keg.get("ref_pic"):
            pic_polnep_nama, pic_polnep_jab = _resolve_afiliasi(
                primary_keg.get("ref_pic", ""), afiliasi_by_id, person_by_id
            )
        if not pic_polnep_nama:
            pic_polnep_nama = ttd_polnep_nama
            pic_polnep_jab = ttd_polnep_jab
        elif not pic_polnep_jab and pic_polnep_nama == ttd_polnep_nama:
            pic_polnep_jab = ttd_polnep_jab
        if not pic_polnep_jab:
            pic_polnep_jab = "Dosen"

        luaran, luaran_jumlah, luaran_satuan = _select_first_output(
            kegiatan_ids, outputs_by_kegiatan
        )

        tgl_pen_iso = dok.get("tanggal_penetapan", "").strip()
        tgl_mulai_iso = dok.get("tanggal_mulai", "").strip()
        tgl_berakhir_iso = dok.get("tanggal_berakhir", "").strip()
        jenis_dok = tpk.get("jenis_dokumen", "").strip()

        records.append(
            {
                "doc_id": doc_id,
                "ref_pengajuan_kerjasama": ref_pengajuan,
                "status_laporkerma": dok.get("status_laporkerma", "").strip(),
                "link_dokumen": dok.get("link_dokumen", "").strip(),
                "Status": _compute_active_status(tgl_berakhir_iso, today),
                "Tanggal_Penetapan_ISO": tgl_pen_iso,
                "Tanggal_Mulai_ISO": tgl_mulai_iso,
                "Tanggal_Berakhir_ISO": tgl_berakhir_iso,
                "Tanggal_Penetapan": _format_form_date(tgl_pen_iso),
                "Tanggal_Mulai": _format_form_date(tgl_mulai_iso),
                "Tanggal_Berakhir": _format_form_date(tgl_berakhir_iso),
                "Jenis_Dokumen_Kerja_Sama": jenis_dok,
                "Nomor_Dokumen": dok.get("nomor_dokumen", "").strip(),
                "MOU": doc_nomor_by_id.get(
                    dok.get("ref_dokumen_induk", "").strip(), ""
                ),
                "Judul_Kerja_Sama": _build_judul_kerjasama(
                    tpk.get("judul_dokumen", ""),
                    mitra_display,
                    tpk.get("tentang", ""),
                ),
                "Deskripsi": dok.get("deskripsi", "").strip(),
                "Mitra_List": mitra_list,
                "Mitra": mitra_display,
                "Nama_Penandatangan_Polnep": ttd_polnep_nama,
                "Jabatan_Penandatangan_Polnep": ttd_polnep_jab,
                "PIC_Polnep": pic_polnep_nama,
                "Jabatan_PIC_Polnep": pic_polnep_jab,
                "Unit_Pelaksana": unit_names,
                "Unit_Pelaksana_Fallback": unit_fallbacks,
                "Kegiatan": ruang_lingkup_by_id.get(
                    primary_keg.get("ref_ruang_lingkup", "").strip(), ""
                ),
                "Nilai_Kontrak": primary_keg.get("nilai_kontrak", "").strip(),
                "alokasi_anggaran": primary_keg.get("alokasi_anggaran", "").strip(),
                "income_generate": primary_keg.get("income_generate", "").strip(),
                "Sasaran": primary_keg.get("sasaran_kegiatan", "").strip(),
                "Indikator_Kinerja": primary_keg.get("indikator_kinerja", "").strip(),
                "Link_Laporan_Kegiatan": primary_keg.get(
                    "link_laporan_kegiatan", ""
                ).strip(),
                "Luaran": luaran,
                "Luaran_Jumlah": luaran_jumlah,
                "Luaran_Satuan": luaran_satuan,
            }
        )

    def _sort_key(rec: dict[str, Any]) -> tuple[str, int]:
        jenis = rec["Jenis_Dokumen_Kerja_Sama"].upper()
        jenis_order = 1 if jenis == "MOU" else (2 if jenis == "PKS" else 3)
        return (rec["Tanggal_Mulai_ISO"] or "9999-99-99", jenis_order)

    records.sort(key=_sort_key)
    return records


def get_laporkerma_doc(
    doc_id: str, data_dir: Path | None = None
) -> dict[str, Any]:
    """Lookup a single document by exact ID, unique ID prefix, or exact Nomor_Dokumen."""
    query = doc_id.strip()
    if not query:
        raise ValueError("Document ID cannot be empty.")

    all_records = load_laporkerma_records(data_dir=data_dir, include_all=True)

    exact = [r for r in all_records if r["doc_id"] == query]
    if exact:
        return exact[0]

    by_nomor = [r for r in all_records if r["Nomor_Dokumen"] == query]
    if len(by_nomor) == 1:
        return by_nomor[0]
    if len(by_nomor) > 1:
        raise ValueError(f"Ambiguous Nomor_Dokumen '{query}' ({len(by_nomor)} matches).")

    by_prefix = [r for r in all_records if r["doc_id"].startswith(query)]
    if len(by_prefix) == 1:
        return by_prefix[0]
    if len(by_prefix) > 1:
        ids = ", ".join(r["doc_id"] for r in by_prefix[:5])
        raise ValueError(f"Ambiguous document ID prefix '{query}': {ids}")

    raise ValueError(f"Document '{query}' not found in T_dokumen_kerjasama.")


def mark_laporkerma_status(
    doc_id: str,
    status: str = "SUDAH",
    *,
    folder_id: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Update status_laporkerma in Google Sheets, then sync to local TSV and Firestore."""
    target_folder = folder_id or SHEETS_FOLDER_ID
    if not target_folder:
        raise ValueError(
            "Missing folder_id. Set GOOGLE_SHEETS_FOLDER_ID in .env or pass --folder-id."
        )

    creds = get_credentials()
    drive = DriveClient(creds)
    sheets = SheetsClient(creds)
    sheet_map = discover_table_spreadsheets(drive, target_folder)

    info = sheet_map.get("T_dokumen_kerjasama")
    if not info:
        raise ValueError("Google Sheet for table T_dokumen_kerjasama not found in folder.")

    spreadsheet_id = info["id"]
    sheet_title = sheets.get_first_sheet_title(spreadsheet_id)
    headers, rows = sheets.read_table(
        spreadsheet_id,
        sheet_name=sheet_title,
        date_columns=DATE_COLUMNS["T_dokumen_kerjasama"],
    )

    if "id" not in headers or "status_laporkerma" not in headers:
        raise ValueError(
            "T_dokumen_kerjasama sheet is missing 'id' or 'status_laporkerma' column."
        )

    id_idx = headers.index("id")
    status_idx = headers.index("status_laporkerma")
    nomor_idx = headers.index("nomor_dokumen") if "nomor_dokumen" in headers else None

    target_row: list[str] | None = None
    for row in rows:
        if id_idx < len(row) and row[id_idx].strip() == doc_id.strip():
            target_row = list(row)
            break

    if target_row is None:
        raise ValueError(
            f"Document ID '{doc_id}' not found in T_dokumen_kerjasama Google Sheet."
        )

    old_status = target_row[status_idx] if status_idx < len(target_row) else ""
    nomor_dokumen = (
        target_row[nomor_idx] if nomor_idx is not None and nomor_idx < len(target_row) else ""
    )
    target_row[status_idx] = status

    updated = sheets.update_row_by_id(
        spreadsheet_id, doc_id.strip(), target_row, sheet_name=sheet_title
    )
    if not updated:
        raise RuntimeError(f"Failed to update row '{doc_id}' in Google Sheet.")

    pull_res = pull_all_tables(folder_id=target_folder, data_dir=data_dir, force=True)
    push_res = push_all_tables(
        data_dir=data_dir, tables=["T_dokumen_kerjasama"]
    )

    return {
        "doc_id": doc_id.strip(),
        "nomor_dokumen": nomor_dokumen,
        "old_status": old_status,
        "new_status": status,
        "pull": pull_res,
        "push": push_res,
    }
