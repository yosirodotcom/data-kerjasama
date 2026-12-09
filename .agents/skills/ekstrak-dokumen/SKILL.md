---
name: ekstrak-dokumen
description: >-
  Alur standar ekstraksi dokumen kerja sama (PDF attach di chat, PDF di Google Drive,
  atau Google Docs pengajuan/SPKSe) menjadi file staging Markdown untuk direviu pengguna
  sebelum di-sync ke Google Drive, Google Sheets, TSV lokal, dan Cloud Firestore.
  Gunakan skill ini saat pengguna meminta ekstraksi dokumen (mis. "tolong ekstrak dokumen ini",
  "ekstrak PDF/GDoc ini").
---

# Ekstraksi & Reviu Dokumen Kerja Sama

Alur standar setiap kali pengguna meminta ekstraksi dokumen (dari file attach di jendela conversation, PDF di Google Drive, atau Google Docs pengajuan/SPKSe):

1. **Drive Folders Referensi:**
   - **Penyimpanan Dokumen Scan (2026/Scans):** `15Y7NYl8hrwDN9dBfbdjgzlM3p-JEP4q2` (di dalam `1nh_SCZHn-LIxrst4LAHfvb9o1Ez8PJha`). Pola penamaan file: `<NoUrut> - <Jenis> - [Topik - ]<Mitra>.pdf` (contoh: `2490 - PKS - Bank Indonesia.pdf`, `9980 - PKS - PKM - Peternakan Kamaludin.pdf`).
   - **Folder SPKSe (Google Docs Pengajuan):** `1GtFWliU7r3d-8WNDVISBP_-k5q8Tn8ed` (subfolder 2026: `1Cf5Ns10T7Oj8MbxfRwJipuu6wEvzCSyb`).
2. **Baca Sumber Dokumen:**
   - File attach di conversation → baca langsung.
   - File/link Google Drive atau Google Docs → unduh/ekspor lewat `.venv\Scripts\python.exe -m data_kerjasama.cli drive fetch "<id_or_url>"`.
   - Jika sumber berupa PDF kerja sama (atau jika relevan), cek apakah ada dokumen SPKSe terkait di folder SPKSe untuk melengkapi `T_pengajuan_kerjasama`, rincian kegiatan, tim pelaksana, dan luaran.
3. **Cek Data Eksisting & Referensi (WAJIB sebelum menyusun tabel):**
   - Jalankan `check categories` untuk mengambil daftar lengkap `N_unit`, `N_ruang_lingkup`, `N_IKU`, `N_kategori_mitra`, dan nilai kategori persis (case-sensitive).
   - Jalankan `check mitra "<nama>"` untuk mengecek:
     - **Reuse ID:** jika mitra sudah ada di `T_mitra`, gunakan `id` yang sudah ada dengan aksi `REUSE` (jangan buat baris duplikat).
     - **Deteksi Overlap:** periksa apakah mitra masih memiliki PKS/Kontrak/PSM berstatus aktif (`ACTIVE`) dengan ruang lingkup/tanggal yang berpotensi tumpang tindih; tandai sebagai peringatan keras bila ditemukan.
     - **Deteksi Induk MoU:** untuk PKS/PSM/IA/Kontrak, periksa apakah mitra sudah memiliki `MOU` (`MOU_INDUK_CANDIDATE`) untuk diisikan/disarankan pada `T_dokumen_kerjasama.ref_dokumen_induk`, meskipun tidak disebutkan di PDF.
   - Jalankan `check person "<nama>"` untuk setiap penandatangan, PIC, inisiator, dan tim pelaksana agar memakai `T_person.id` dan `M_afiliasi_person.id` yang sudah ada bila cocok (`REUSE`). Untuk baris baru (`INSERT`), buat ID 8 karakter hex huruf kecil (`secrets.token_hex(4)`).
4. **Aturan Kategori & Lingkup Kegiatan:**
   - **Case-sensitive:** semua nilai kategori (`N_ruang_lingkup`, `T_kegiatan.sub_kategori`, `T_mitra.sub_kategori_mitra`, `T_pengajuan_kerjasama.jenis_dokumen`, dll.) harus persis sama huruf besar/kecilnya dengan data di tabel.
   - **Kecocokan tidak pasti:** jika istilah di dokumen berbeda dari kategori di tabel, pilih kategori terdekat **dan cantumkan peringatan eksplisit** pada bagian catatan reviu agar pengguna memeriksanya.
   - **Penambahan kegiatan (`T_kegiatan`, `T_output`, `M_kegiatan`, `M_IKU`, `M_unit_pelaksana`):**
     - `MOU` umumnya **tidak** menambah kegiatan.
     - `PKS` / `PSM` / `KONTRAK` / `RENCANA IMPLEMENTASI` bisa ditambah kegiatan atau tidak tergantung isi dokumen (termasuk SPKSe) serta arahan pengguna — berikan rekomendasi yang jelas saat reviu.
5. **Tulis File Staging Markdown (`staging/<slug>.md`):**
   - Tulis draf ekstraksi ke `staging/<slug>.md` dengan format standar `staging.py` (metadata `upload_local_path`, `upload_folder_id`, `upload_filename`, bagian `## Peringatan & Catatan Reviu`, dan tabel `## <TABLE_NAME>` berkolom pertama `_action` bernilai `REUSE`, `INSERT`, atau `UPDATE`).
   - Jika dokumen berasal dari attach chat dan belum ada di Drive `2026/Scans`, set `link_dokumen` menjadi `PENDING_UPLOAD` serta isi `upload_local_path`, `upload_folder_id` (`15Y7NYl8hrwDN9dBfbdjgzlM3p-JEP4q2`), dan `upload_filename` sesuai pola penamaan `2026/Scans`.
   - Di dalam tabel staging, tanggal wajib ISO `YYYY-MM-DD`; di penjelasan chat, tampilkan tanggal sebagai `dd-MMM-YYYY`.
   - Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli staging validate staging/<slug>.md` sebelum menyerahkan ke pengguna.
6. **Reviu & Persetujuan Pengguna (WAJIB sebelum sync):**
   - Sajikan ringkasan temuan, seluruh peringatan (overlap PKS, kandidat induk MoU, ketidakcocokan kategori, saran ada/tidaknya kegiatan), dan tautan ke `staging/<slug>.md` agar pengguna bisa langsung mengedit file tersebut jika perlu.
   - **Buka diskusi reviu dan selalu tanyakan secara eksplisit apakah data sudah siap untuk di-sync ke semuanya** (Drive, Google Sheets, TSV, dan Firestore).
   - **Jangan** jalankan `staging apply` sebelum pengguna memberi konfirmasi siap sync. Setelah pengguna menyetujui (dan selesai mengedit jika ada perubahan), jalankan:
     - `.venv\Scripts\python.exe -m data_kerjasama.cli staging validate staging/<slug>.md`
     - `.venv\Scripts\python.exe -m data_kerjasama.cli staging apply staging/<slug>.md`
