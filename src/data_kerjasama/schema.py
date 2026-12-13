"""Canonical schema definitions derived from schema.txt (parent-before-child order)."""

from __future__ import annotations

SCHEMA_COLUMNS: dict[str, tuple[str, ...]] = {
    "N_unit": ("id", "unit", "kategori", "kampus", "jurusan"),
    "N_ruang_lingkup": (
        "id",
        "ruang_lingkup",
        "jenis_kerjasama",
        "kategori",
        "keterangan",
    ),
    "N_IKU": ("id", "iku", "keterangan"),
    "N_kategori_mitra": ("id", "kategori_mitra"),
    "T_mitra": (
        "id",
        "mitra",
        "kategori_mitra",
        "profil",
        "sub_kategori_mitra",
        "alamat",
        "negara_mitra",
        "provinsi_mitra",
        "kabupaten_kota_mitra",
        "email",
        "telepon",
        "kodepos",
        "website",
        "logo",
    ),
    "T_person": ("id", "nama", "email", "telepon", "alamat", "salutation"),
    "M_afiliasi_person": (
        "id",
        "ref_person",
        "jenis_afiliasi",
        "ref_mitra",
        "ref_unit_polnep",
        "jabatan",
        "status_aktif",
    ),
    "T_pengajuan_kerjasama": (
        "id",
        "status_pengajuan",
        "tanggal_pengajuan",
        "sifat_pengajuan",
        "jenis_dokumen",
        "judul_dokumen",
        "tentang",
        "durasi_perjanjian",
        "satuan_durasi_perjanjian",
        "inisiasi",
        "ref_unit_polnep",
        "ref_inisiator",
        "link_pengajuan_kerjasama",
    ),
    "T_dokumen_kerjasama": (
        "id",
        "status_laporkerma",
        "ref_pengajuan_kerjasama",
        "ref_dokumen_induk",
        "deskripsi",
        "link_dokumen",
        "nomor_dokumen",
        "tanggal_penetapan",
        "ref_penandatangan",
        "tanggal_mulai",
        "tanggal_berakhir",
        "kelengkapan_data",
    ),
    "T_kegiatan": (
        "id",
        "link_pengajuan_kerjasama",
        "link_laporan_kegiatan",
        "foto_kegiatan",
        "ref_pic",
        "wilayah_kerjasama",
        "ref_ruang_lingkup",
        "sub_kategori",
        "nama_kegiatan",
        "deskripsi_kegiatan",
        "tgl_mulai",
        "tgl_selesai",
        "nilai_kontrak",
        "alokasi_anggaran",
        "income_generate",
        "sasaran_kegiatan",
        "indikator_kinerja",
    ),
    "T_output": (
        "id",
        "ref_kegiatan",
        "output",
        "jumlah",
        "satuan",
        "link_bukti",
        "keterangan",
    ),
    "M_ruang_lingkup": ("id", "ref_dokumen_kerjasama", "ref_ruang_lingkup"),
    "M_mitra_bekerjasama": (
        "id",
        "ref_pengajuan_kerjasama",
        "ref_mitra",
        "ref_pic_mitra",
        "ref_penandatangan_mitra",
        "nomor_dokumen_mitra",
    ),
    "M_IKU": ("id", "ref_kegiatan", "ref_IKU"),
    "M_kegiatan": ("id", "ref_dokumen_kerjasama", "ref_kegiatan"),
    "M_unit_pelaksana": (
        "id",
        "ref_kegiatan",
        "ref_person",
        "ref_unit",
        "status",
        "no_id",
        "jabatan",
    ),
}

TABLES: tuple[str, ...] = tuple(SCHEMA_COLUMNS.keys())

DATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "T_pengajuan_kerjasama": ("tanggal_pengajuan",),
    "T_dokumen_kerjasama": (
        "tanggal_penetapan",
        "tanggal_mulai",
        "tanggal_berakhir",
    ),
    "T_kegiatan": ("tgl_mulai", "tgl_selesai"),
}

INT_COLUMNS: dict[str, tuple[str, ...]] = {
    "T_pengajuan_kerjasama": ("durasi_perjanjian",),
    "T_output": ("jumlah",),
}

FLOAT_COLUMNS: dict[str, tuple[str, ...]] = {
    "T_kegiatan": ("nilai_kontrak", "alokasi_anggaran", "income_generate"),
}

BOOL_COLUMNS: dict[str, tuple[str, ...]] = {
    "T_dokumen_kerjasama": ("kelengkapan_data",),
    "M_afiliasi_person": ("status_aktif",),
}
