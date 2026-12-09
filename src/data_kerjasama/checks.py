"""Local TSV lookup and cross-check helpers using Polars."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import polars as pl

from data_kerjasama.config import DATA_DIR

_CATEGORICAL_COLUMNS: dict[str, tuple[str, ...]] = {
    "T_pengajuan_kerjasama": (
        "status_pengajuan",
        "sifat_pengajuan",
        "jenis_dokumen",
        "satuan_durasi_perjanjian",
        "inisiasi",
    ),
    "T_dokumen_kerjasama": ("status_laporkerma", "kelengkapan_data"),
    "T_mitra": ("sub_kategori_mitra",),
    "T_person": ("salutation",),
    "T_kegiatan": ("wilayah_kerjasama", "sub_kategori"),
    "M_afiliasi_person": ("jenis_afiliasi", "status_aktif"),
    "M_unit_pelaksana": ("status",),
}


def load_tsv(table_name: str, data_dir: Path | None = None) -> pl.DataFrame:
    """Read a local TSV table with all columns preserved as strings."""
    base_dir = data_dir or DATA_DIR
    path = base_dir / f"{table_name}.tsv"
    if not path.exists():
        raise FileNotFoundError(f"TSV table not found: {path}")
    return pl.read_csv(path, separator="\t", infer_schema=False).fill_null("")


def find_mitra(
    query: str, data_dir: Path | None = None, limit: int = 20
) -> list[dict[str, str]]:
    """Find mitra rows matching query (substring first, then token fallback)."""
    df = load_tsv("T_mitra", data_dir)
    q = query.strip().lower()
    if not q:
        return []

    matches = df.filter(pl.col("mitra").str.to_lowercase().str.contains(q, literal=True))
    if matches.is_empty():
        tokens = [t for t in q.split() if len(t) >= 2]
        if tokens:
            expr = pl.lit(True)
            for tok in tokens:
                expr = expr & pl.col("mitra").str.to_lowercase().str.contains(
                    tok, literal=True
                )
            matches = df.filter(expr)
            if matches.is_empty():
                any_expr = pl.lit(False)
                for tok in tokens:
                    any_expr = any_expr | pl.col("mitra").str.to_lowercase().str.contains(
                        tok, literal=True
                    )
                matches = df.filter(any_expr)

    cols = ["id", "mitra", "kategori_mitra", "sub_kategori_mitra", "alamat"]
    return matches.select([c for c in cols if c in matches.columns]).head(limit).to_dicts()


def get_mitra_history(
    mitra_id: str, data_dir: Path | None = None, as_of: date | None = None
) -> list[dict[str, Any]]:
    """Return cooperation submissions and documents linked to mitra_id."""
    ref_date = (as_of or date.today()).isoformat()
    m_mitra = load_tsv("M_mitra_bekerjasama", data_dir).filter(
        pl.col("ref_mitra") == mitra_id
    )
    if m_mitra.is_empty():
        return []

    pengajuan = load_tsv("T_pengajuan_kerjasama", data_dir)
    dokumen = load_tsv("T_dokumen_kerjasama", data_dir)

    joined = (
        m_mitra.select(["ref_pengajuan_kerjasama", "nomor_dokumen_mitra"])
        .unique(subset=["ref_pengajuan_kerjasama"])
        .join(
            pengajuan.select(
                [
                    pl.col("id").alias("pengajuan_id"),
                    "status_pengajuan",
                    "tanggal_pengajuan",
                    "sifat_pengajuan",
                    "jenis_dokumen",
                    "judul_dokumen",
                    "tentang",
                ]
            ),
            left_on="ref_pengajuan_kerjasama",
            right_on="pengajuan_id",
            how="left",
        )
        .join(
            dokumen.select(
                [
                    pl.col("id").alias("dokumen_id"),
                    "ref_pengajuan_kerjasama",
                    "ref_dokumen_induk",
                    "nomor_dokumen",
                    "tanggal_mulai",
                    "tanggal_berakhir",
                    "link_dokumen",
                ]
            ),
            on="ref_pengajuan_kerjasama",
            how="left",
        )
        .fill_null("")
    )

    records: list[dict[str, Any]] = []
    for row in joined.to_dicts():
        tgl_end = row.get("tanggal_berakhir", "")
        status = row.get("status_pengajuan", "")
        jenis = row.get("jenis_dokumen", "")
        is_active = (bool(tgl_end) and tgl_end >= ref_date) or (
            not tgl_end and status == "ON PROCESS"
        )
        records.append(
            {
                "pengajuan_id": row.get("ref_pengajuan_kerjasama", ""),
                "dokumen_id": row.get("dokumen_id", ""),
                "status_pengajuan": status,
                "tanggal_pengajuan": row.get("tanggal_pengajuan", ""),
                "sifat_pengajuan": row.get("sifat_pengajuan", ""),
                "jenis_dokumen": jenis,
                "judul_dokumen": row.get("judul_dokumen", ""),
                "tentang": row.get("tentang", ""),
                "nomor_dokumen": row.get("nomor_dokumen", ""),
                "nomor_dokumen_mitra": row.get("nomor_dokumen_mitra", ""),
                "ref_dokumen_induk": row.get("ref_dokumen_induk", ""),
                "tanggal_mulai": row.get("tanggal_mulai", ""),
                "tanggal_berakhir": tgl_end,
                "link_dokumen": row.get("link_dokumen", ""),
                "is_active": is_active,
                "is_mou_candidate": jenis == "MOU" and bool(row.get("dokumen_id")),
            }
        )

    records.sort(
        key=lambda r: (
            not r["is_active"],
            r["tanggal_berakhir"] or "9999-99-99",
            r["tanggal_pengajuan"],
        ),
        reverse=False,
    )
    return records


def find_person(
    query: str, data_dir: Path | None = None, limit: int = 20
) -> list[dict[str, str]]:
    """Find persons matching query along with their affiliations."""
    persons = load_tsv("T_person", data_dir)
    q = query.strip().lower()
    if not q:
        return []

    matched = persons.filter(
        pl.col("nama").str.to_lowercase().str.contains(q, literal=True)
    )
    if matched.is_empty():
        return []

    afiliasi = load_tsv("M_afiliasi_person", data_dir)
    mitra = load_tsv("T_mitra", data_dir).select(
        [pl.col("id").alias("ref_mitra"), pl.col("mitra").alias("mitra_nama")]
    )
    unit = load_tsv("N_unit", data_dir).select(
        [pl.col("id").alias("ref_unit_polnep"), pl.col("unit").alias("unit_nama")]
    )

    joined = (
        matched.select(
            [
                pl.col("id").alias("person_id"),
                "nama",
                "salutation",
                "email",
                "telepon",
            ]
        )
        .join(
            afiliasi.select(
                [
                    pl.col("id").alias("afiliasi_id"),
                    "ref_person",
                    "jenis_afiliasi",
                    "ref_mitra",
                    "ref_unit_polnep",
                    "jabatan",
                    "status_aktif",
                ]
            ),
            left_on="person_id",
            right_on="ref_person",
            how="left",
        )
        .join(mitra, on="ref_mitra", how="left")
        .join(unit, on="ref_unit_polnep", how="left")
        .fill_null("")
    )
    return joined.head(limit).to_dicts()


def get_categorical_values(data_dir: Path | None = None) -> dict[str, Any]:
    """Load exact case-sensitive reference tables and distinct categorical values."""
    ref_tables = {
        "N_unit": load_tsv("N_unit", data_dir)
        .select(["id", "unit", "kategori", "kampus", "jurusan"])
        .to_dicts(),
        "N_ruang_lingkup": load_tsv("N_ruang_lingkup", data_dir)
        .select(["id", "ruang_lingkup", "jenis_kerjasama", "kategori"])
        .to_dicts(),
        "N_IKU": load_tsv("N_IKU", data_dir)
        .select(["id", "iku", "keterangan"])
        .to_dicts(),
        "N_kategori_mitra": load_tsv("N_kategori_mitra", data_dir)
        .select(["id", "kategori_mitra"])
        .to_dicts(),
    }

    enums: dict[str, dict[str, list[str]]] = {}
    for table, cols in _CATEGORICAL_COLUMNS.items():
        df = load_tsv(table, data_dir)
        table_vals: dict[str, list[str]] = {}
        for col in cols:
            if col not in df.columns:
                continue
            vals = sorted(
                {
                    v
                    for v in df[col].to_list()
                    if v and not (table == "T_pengajuan_kerjasama" and col == "jenis_dokumen" and v == "#N/A")
                }
            )
            table_vals[col] = vals
        enums[table] = table_vals

    return {"references": ref_tables, "enums": enums}
