## Coding Behavior Rules (STRICT)

These rules govern **how** the agent writes code in this repository. They bias toward caution over speed; for truly trivial tasks (typo fix, one-line change), use judgment.

### 1. Think Before Coding
**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State assumptions explicitly. If uncertain, **ask**. Match the user's language (default to Bahasa Indonesia; reply in English when prompted in English).
- If a request has multiple interpretations, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.
- Before touching data shapes or interfaces, inspect the actual schema, types, or config files in the repo instead of guessing field names.

### 2. Simplicity First
**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code (code used once does not need a generic config-driven wrapper).
- No "flexibility" or "configurability" that wasn't requested.
- No defensive error handling for impossible scenarios or already-validated internal data.
- Do not add new dependencies unless the task genuinely requires it — ask first.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: *"Would a senior engineer say this is overcomplicated?"* If yes, simplify.

### 3. Surgical Changes
**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing project conventions and style, even if you'd do it differently.
- If you notice unrelated dead code or bugs, **mention** them — don't delete or fix them silently.
- Never hand-edit generated files; update their source or generator script instead.
- Never modify raw data files unless the task is explicitly about data.

When your changes create orphans:
- Remove imports/variables/functions that **your** changes made unused.
- Don't remove pre-existing dead code unless asked.

**The test:** every changed line should trace directly to the user's request.

> **Interaction with the Architectural Guidelines below:** modular structure rules apply to **new** code. Do not restructure existing files to fit them unless the user asks — propose the refactor instead.

### 4. Goal-Driven Execution
**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals before coding:
- "Add a feature" → "Behavior matches requirements; project type-check, lint, tests, and build pass."
- "Fix a bug" → "Reproduce it first (describe the steps/data that trigger it), then confirm it no longer occurs."
- "Refactor X" → "Checks and build pass before and after; observable behavior is unchanged."

For multi-step tasks, state a brief plan first:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria allow independent verification. Weak criteria ("make it work") require constant clarification.

**These rules are working if:** diffs contain fewer unnecessary changes, fewer rewrites happen due to overcomplication, and clarifying questions come *before* implementation rather than after mistakes.

---

## Architectural Guidelines & Conventions

To maintain a clean, modular, and maintainable codebase, **all new development** should follow these structural principles:

### 1. Separation of Concerns
- Keep presentation/UI, business logic, and data access cleanly separated.
- Avoid mixing data fetching, heavy transformations, and rendering logic in the same file.

### 2. Modularity (No Monoliths)
- Do not combine complex views, tables, charts, and business logic into a single monolithic file.
- Split reusable UI primitives, domain-specific components, and shared utilities into focused modules as the project grows.

### 3. Shared Types & Contracts
- Centralize shared interfaces, types, and data models in a dedicated module so all layers import from a single source of truth.

---

## Project Context & Architecture Decisions

> Summary of backend architecture discussions so new conversations have full context without re-explaining.

### 1. System Ecosystem
- **AppSheet (separate project):** Reads and writes directly to Google Sheets.
- **Web Dashboard (separate project):** Analytics and tables; should read/sync from Firebase instead of Google Sheets.
- **This Repo (`data-kerjasama`):** Local backend/CLI toolkit used with Antigravity IDE to:
  - Connect to Google Drive, read PDFs / Google Docs, and extract structured cooperation data.
  - Perform CRUD and keep **Google Sheets**, **Firebase**, and **local TSV storage** in sync.
  - Query local TSV files to answer ad-hoc analytical questions in Antigravity.

### 2. Schema Summary (`schema.txt`)
16 normalized relational tables defined in DBML (`schema.txt`), all using `id varchar [primary key]`:
- **Main (`T_`):** `T_pengajuan_kerjasama`, `T_dokumen_kerjasama` (1:1 with `T_pengajuan_kerjasama` via unique `ref_pengajuan_kerjasama`, self-referencing `ref_dokumen_induk`), `T_mitra`, `T_person`, `T_kegiatan`, `T_output`.
- **Mapping / Many-to-Many (`M_`):** `M_ruang_lingkup`, `M_afiliasi_person` (`"Internal Polnep"` vs `"Mitra Eksternal"`), `M_mitra_bekerjasama`, `M_IKU`, `M_kegiatan`, `M_unit_pelaksana`.
- **Nomenclature / Reference (`N_`):** `N_unit`, `N_ruang_lingkup`, `N_IKU`, `N_kategori_mitra`.
- **Catatan Lokasi `link_pengajuan_kerjasama`:** Kolom `link_pengajuan_kerjasama` kini berada di `T_pengajuan_kerjasama` (bukan lagi di `T_kegiatan`). Kolom lama di Google Sheets `T_kegiatan` bersifat *deprecated* menunggu penghapusan manual dan sudah dikecualikan dari `schema.py` serta Cloud Firestore.

### 3. Architecture & Sync Direction
- **Recommended Topology:** **Google Sheets** acts as the primary write-master (due to AppSheet coupling), synced downstream to **Firebase** (for the Web Dashboard) and **local TSV** cache (1 TSV file per table for local querying).
- **Write Integrity:** Multi-table writes must respect foreign-key dependency order (parents before children) and use stable `id` values as keys rather than Google Sheet row numbers.

### 4. Open Decisions (TBD)
- **Firebase service & read model (Decided):** **Cloud Firestore** with 1:1 normalized collections matching `schema.txt`; images remain stored in **Google Drive** (referenced via Drive IDs/links).
- **Sync trigger for AppSheet edits (TBD):** Near real-time (AppSheet Automation webhook / Apps Script) vs. scheduled/on-demand sync.

### 5. Date Storage & Display Convention
- **Storage (`data/*.tsv` & Firebase):** Always store dates as ISO `YYYY-MM-DD` for unambiguous sorting, filtering, and Polars date parsing.
- **Display (MANDATORY in all responses, tables, CLI outputs, and reports):** Always format dates shown to the user as `dd-MMM-YYYY` with 3-letter Indonesian month abbreviations (`Jan`, `Feb`, `Mar`, `Apr`, `Mei`, `Jun`, `Jul`, `Agt`, `Sep`, `Okt`, `Nov`, `Des`), e.g. `12-Des-2026`.

### 6. Chat Triggers & Workspace Skills
- **`Sync Gsheet`** (case-insensitive): Run `.venv\Scripts\python.exe -m data_kerjasama.cli sync` to incrementally pull Google Sheets → `data/*.tsv` (with ISO `YYYY-MM-DD` dates) and push changed/deleted docs → Cloud Firestore, then summarize what changed.
- **Antrean Dokumen Belum Diinput** (mis. *"list kan dokumen yang belum di input datanya"*, *"antrean dokumen belum diinput"*): Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli drive list --folder-id 1F1xB-F8qIIgIzodJRBI_NpZYIvOZyMqn --limit 100` pada folder `My Drive\0. Dokumen Kerjasama\1. Dokumen Perjanjian\Dok Belum di Input` dan tampilkan daftarnya ke pengguna.
- **Workspace Skills (`.agents/skills/<nama>/SKILL.md`):** Multi-step feature workflows live as on-demand workspace skills instead of bloating this file (e.g., `ekstrak-dokumen` for document extraction & review, `lacak-kerjasama` for 4-source person/mitra cooperation tracing).

### 7. Notion MCP Default Scope (STRICT)
- **Root Page Default & Batas Cakupan:** Semua operasi Notion MCP (`notion_notion`) di repositori ini hanya menargetkan halaman root **`Unit Kerja Sama`** beserta sub-halaman dan database di dalamnya:
  - **Root Page:** `Unit Kerja Sama` — URL `https://app.notion.com/p/46f9795426f54cfa9893be709f6fb07e` (ID: `46f97954-26f5-4cfa-9893-be709f6fb07e`)
  - **Sub-halaman & Database di bawahnya:**
    - `Task Rutin` (DB): `160afa17-6e51-80e8-bbd7-f826181b16d7` (`collection://160afa17-6e51-81ab-80d2-000b904fc51b`)
    - `Drafting Dokumen Kerja Sama` (Page): `33dafa17-6e51-80b2-83da-e5a4b4f80a1e` → DB `Dokumen Kerja Sama`: `33dafa17-6e51-80c1-822b-d182daa563f4`
    - `Penawaran Kerja Sama` (Page): `306afa17-6e51-8036-905c-eeec3ade99e7` → DB `Penawaran Kerja Sama`: `306afa17-6e51-805d-ad32-c0b40597761d`
    - `Tasks Load` (Page): `1b8afa17-6e51-803e-ae42-ed7b89690f27`
    - `Calendar` (Page): `234afa17-6e51-80bf-8ba2-eff1aee9a85b`
    - `Notes` (Page): `2aaafa17-6e51-80e1-8578-ee91553a1be` (`collection://2aaafa17-6e51-80fc-b9b0-000b1ddc1065`)
- **Aturan Wajib:**
  - Setiap pemanggilan `notion-search` WAJIB menyertakan `page_url: "https://app.notion.com/p/46f9795426f54cfa9893be709f6fb07e"` (atau `data_source_url` dari database di dalam `Unit Kerja Sama`).
  - JANGAN membaca, mencari, membuat, mengubah, memindahkan, atau menghapus halaman/database di luar `Unit Kerja Sama` kecuali pengguna meminta secara eksplisit.
  - Jika pengguna menyebut "Notion" tanpa menyebut halaman spesifik, default ke `Unit Kerja Sama` dan turunannya.
- **Aturan Sinkronisasi Otomatis ke Notion (DB `Dokumen Kerja Sama` — `collection://33dafa17-6e51-8045-810e-000b7c60a715`):**
  - **Input/Update Data ke GSheet / KSP App (`staging apply` Opsi 1 atau pembaruan data):** Cari task mitra terkait di Notion DB `Dokumen Kerja Sama`, lalu centang `KSP App = "__YES__"` (serta properti relevan lain yang sudah terpenuhi bila masih `__NO__`, seperti `SPKSe`, `Scan`, `Lap. Kegiatan`, `Data Mitra Lengkap`).
  - **Pelaporan LaporKerma Selesai (`laporkerma mark-done`):** Cari task mitra terkait di Notion DB `Dokumen Kerja Sama`, lalu centang `LaporKerma = "__YES__"` (dan `LapKerma Keg. = "__YES__"` bila laporan kegiatan di LaporKerma juga telah diunggah).
  - **Pengajuan Kerja Sama Baru (Opsi 2 / SPKSe masuk):** Cek apakah task mitra sudah ada di Notion DB `Dokumen Kerja Sama`; jika sudah ada, perbarui propertinya (`SPKSe = "__YES__"`, `Status = "In progress"`, `Jenis`, `Kegiatan`, `PIC Polnep`), dan jika belum ada, buat entri task baru di DB tersebut.
  - **Ambiguitas / Tidak Ditemukan:** Jika pencarian menemukan lebih dari satu kandidat task yang ambigu atau tidak menemukan task saat proses update, informasikan kepada pengguna terlebih dahulu sebelum mengubah atau membuat entri baru.

### 8. Telegram Bot Bridge Check (MANDATORY)
- **Pengecekan Status Bot (`@polnep_ks_bot`):** Pada awal percakapan baru maupun saat pengguna melanjutkan percakapan (setelah jeda/sesi baru), cek apakah proses `scripts\telegram_bridge.py` sedang berjalan dengan perintah PowerShell:
  `Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*telegram_bridge*' } | Select-Object -First 1 ProcessId`
- **Jika aktif:** Lanjutkan menjawab permintaan pengguna seperti biasa tanpa perlu menambahkan pengingat.
- **Jika belum aktif:** Informasikan secara singkat kepada pengguna bahwa bot Telegram (`@polnep_ks_bot`) belum aktif dan sertakan perintah untuk menjalankannya (`.venv\Scripts\python.exe scripts\telegram_bridge.py`).

### 9. Data & Tautan Referensi
- **Lokasi:** Semua file referensi lokal disimpan di folder `referensi/` (pengguna dapat menambah file referensi baru atau memperbarui file lama di folder ini; selalu cek isi terbaru folder `referensi/` saat dibutuhkan).
- **Referensi Pegawai Polnep (Nama, NIP, Jabatan):**
  - `referensi/Data PNS Polnep.xlsx` — header di baris 5 (`No`, `NIP`, `Nama`, `Gol`, `Gol2`, `Jab Fungsional`, `Jurusan`, `Status`).
  - `referensi/Data PPPK Polnep.xlsx` — header di baris 5 (`No`, `NIP`, `Nama`, `X`, `Gol2`, `Jab Fungsional`, `Status`; strip whitespace/newline pada kolom `NIP` saat dibaca).
- **Catatan Teknis:** `.venv` tidak menginstal `openpyxl` secara bawaan; baca file `.xlsx` menggunakan modul standar Python (`zipfile` + `xml.etree.ElementTree`) kecuali paket pembaca Excel lain tersedia.
- **Tautan Referensi Online (Website):**
  - `https://www.polnep.ac.id` — Website resmi Politeknik Negeri Pontianak (referensi informasi kelembagaan, profil, struktur organisasi, jurusan/prodi, layanan, berita, dan pengumuman resmi Polnep).
  - *(Daftar ini akan ditambah seiring waktu; saat membutuhkan informasi dari tautan referensi di atas, cari/baca langsung dari situs terkait.)*

---

## Project Stack & Commands

- **Stack:** Python (Google Drive/Sheets/Docs APIs, `firebase-admin`, PDF/Docs extraction, `polars` for local TSV querying and data wrangling — no DuckDB). Go and Rust were evaluated and ruled out to avoid multi-runtime complexity.
- **Data / Backend:** Google Sheets (AppSheet DB) + Cloud Firestore (Web Dashboard DB) + Local TSV (`data/*.tsv`).
- **CLI Commands:**
  - `.venv\Scripts\python.exe -m data_kerjasama.cli sync` (GSheet → Local TSV → Cloud Firestore)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli sheets pull` (GSheet → Local TSV)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli firebase push` (Local TSV → Cloud Firestore)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli drive list` (List Google Drive files)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli drive fetch <id_or_url>` (Download Drive file / export Google Doc)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli drive upload <local_path>` (Upload file to Drive, default `2026/Scans`)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli check categories|mitra|person|trace` (Inspect reference enums, mitra history, person affiliations, and 4-source trace including SPKSe)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli staging validate|apply <md_path>` (Validate and apply Markdown staging to Drive, Sheets, TSV, and Firestore)
  - `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma list|show|login|fill|mark-done` (Otomasi pelaporan dokumen ke portal LaporKerma & update status ke Sheets, TSV, Firestore)
  - `.venv\Scripts\python.exe scripts\telegram_bridge.py` (Menjalankan jembatan Telegram Bot `@polnep_ks_bot` ke Antigravity CLI lokal)
