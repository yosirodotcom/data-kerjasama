---
name: ekstrak-dokumen
description: >-
  Alur standar ekstraksi data kerja sama dari berbagai sumber—dokumen perjanjian
  resmi (MoU/PKS/PSM/IA/Kontrak), surat permohonan kerja sama (PDF/surat masuk),
  SPKSe (Google Docs), maupun data/informasi dari WhatsApp—menjadi file staging
  Markdown (beserta tracker data kurang) untuk direviu pengguna sebelum di-sync ke
  Google Drive, Google Sheets, TSV lokal, Cloud Firestore, dan Google Tasks. Gunakan skill
  ini saat pengguna meminta ekstraksi dokumen atau data pengajuan/kerja sama (mis.
  "tolong ekstrak dokumen ini", "ekstrak PDF/GDoc ini", "ekstrak dari WA").
---

# Ekstraksi & Reviu Dokumen dan Pengajuan Kerja Sama

Alur standar setiap kali pengguna meminta ekstraksi data kerja sama (dari dokumen resmi MoU/PKS/PSM/IA/Kontrak, surat permohonan kerja sama berbentuk PDF/gambar, Google Docs pengajuan/SPKSe, maupun pesan/lampiran WhatsApp):

1. **Drive Folders Referensi:**
   - **Penyimpanan Dokumen Scan (2026/Scans):** `15Y7NYl8hrwDN9dBfbdjgzlM3p-JEP4q2` (di dalam `1nh_SCZHn-LIxrst4LAHfvb9o1Ez8PJha`). Unggah dokumen ke subfolder sesuai `jenis_dokumen`:
     - `1. MoU` (`MOU`): `1c6X7pjsnlR5lUWpfWxLx6fPYzUv9dRvv`
     - `2. PKS` (`PKS`): `1pW8s45Zmi_sc-7Ct3Wk71t2GRFavJylq`
     - `3. PSM` (`PSM`): `1HhjHKHesKk47O44hMj-_jME1eqo_oYUN`
     - `4. IA` (`RENCANA IMPLEMENTASI`): `1AFxjb1STE2mB7__4KiMGEW0Ih7odjeEK`
     - `5. Perjanjian Kerja` (`KONTRAK`): `1TPsGu86wrBK-BEkvYqnk-zpMkeRE1-Sp`
     Pola penamaan file: `<NoUrut> - <Jenis> - [Topik - ]<Mitra>.pdf` (contoh: `2490 - PKS - Bank Indonesia.pdf`, `9980 - PKS - PKM - Peternakan Kamaludin.pdf`).
   - **Folder SPKSe (Google Docs Pengajuan):** `1GtFWliU7r3d-8WNDVISBP_-k5q8Tn8ed` (subfolder 2026: `1Cf5Ns10T7Oj8MbxfRwJipuu6wEvzCSyb`).
   - **Folder Foto Kegiatan AppSheet (`T_kegiatan_Images`):** `1kR0pcQ7TVPKLs6mV4aM2bQy1I3CrV2SV` (`My Drive\appsheet\data\PKSApp-817041472\T_kegiatan_Images`).
   - **Folder Logo Mitra AppSheet (`T_mitra_Images`):** `18qS1BV0mgXIBePZhRF4E5YlvIhDLx2NH` (`My Drive\appsheet\data\PKSApp-817041472\T_mitra_Images`).
   - **Folder Antrean Dokumen Belum Diinput (`Dok Belum di Input`):** `1F1xB-F8qIIgIzodJRBI_NpZYIvOZyMqn` (di dalam `1nh_SCZHn-LIxrst4LAHfvb9o1Ez8PJha`, yaitu `My Drive\0. Dokumen Kerjasama\1. Dokumen Perjanjian\Dok Belum di Input`).
   - **Folder Laporan Pelaksanaan Kerja Sama (`Lap_Kegiatan/2026`):** `1CGhF1pEZQ1RvuM1ybwKhrv8MBRHudzlL` (induk `Lap_Kegiatan`: `1Wzsaf9ppAJATVV-xmYjkngmXfuN0RQl0`), pola penamaan: `<Jenis><NoUrut> - Laporan Pelaksanaan Kerja Sama - <Mitra>.pdf` (contoh: `PKS6260 - Laporan Pelaksanaan Kerja Sama - SMA Negeri 1 Pantai Lunci.pdf`).
2. **Baca Sumber Dokumen / Informasi:**
   - File attach di conversation → baca langsung. File lampiran yang diunggah pengguna di chat tersimpan lokal di `<appDataDir>\brain\<conversation-id>\.user_uploaded\`, sehingga dapat langsung diakses dan diunggah ke Google Drive (`drive upload`) untuk memperoleh `webViewLink` tanpa perlu meminta path lokal ke pengguna.
   - File/link Google Drive atau Google Docs (surat permohonan PDF maupun SPKSe) → unduh/ekspor lewat `.venv\Scripts\python.exe -m data_kerjasama.cli drive fetch "<id_or_url>"`.
   - Informasi dari WhatsApp → baca pesan, kontak, atau lampiran yang dikirim pengguna (atau telusuri percakapan/lampiran via WhatsApp MCP `whatsapp` bila pengguna merujuk percakapan tertentu).
   - Jika sumber berupa PDF kerja sama (atau jika relevan), **wajib** cari dokumen SPKSe / surat permohonan terkait berdasarkan **kecocokan isi dokumen (`fullText`)** (bukan mengandalkan nama file saja, karena nama file SPKSe sering memakai nama pengusul/PIC Polnep), menggunakan `.venv\Scripts\python.exe -m data_kerjasama.cli drive find-spkse "<nama_mitra>" "<penandatangan_mitra>" "<topik_khas_atau_PIC>"` (dan tambahkan `--all-drive` dengan nomor/topik dokumen bila perlu sekalian mendeteksi file Laporan Pelaksanaan Kerja Sama terkait). Setelah menemukan kandidat dengan skor kecocokan tertinggi, ekspor dan baca isi SPKSe memakai `drive fetch "<id_or_url>"` untuk memverifikasi kecocokan serta melengkapi `T_pengajuan_kerjasama`, rincian kegiatan, tim pelaksana (`M_unit_pelaksana`), IKU (`M_IKU`), dan luaran (`T_output`).
3. **Tentukan Mode / Opsi Ekstraksi Data:**
   - **Opsi 1 — Dokumen Perjanjian Resmi Sudah Ditandatangani** (PDF/Doc hasil MoU/PKS/PSM/IA/Kontrak yang sudah resmi di-TTD, dengan atau tanpa surat permohonan/SPKSe/info WhatsApp):
     - **Wajib cek pengajuan eksisting lebih dulu:** sebelum membuat baris `T_pengajuan_kerjasama` baru, periksa `T_pengajuan_kerjasama.tsv`, `M_mitra_bekerjasama.tsv`, dan `staging/missing_data_tracker.md` apakah sudah ada pengajuan sebelumnya untuk mitra/topik tersebut (mis. berstatus `ON PROCESS` dari surat permohonan/SPKSe/WA sebelumnya).
       - Jika **sudah ada pengajuan sebelumnya**: gunakan aksi **`UPDATE`** pada `id` `T_pengajuan_kerjasama` yang sama (ubah `status_pengajuan=FINISHED` dan lengkapi kolom yang sebelumnya kosong) serta `UPDATE`/`REUSE` pada `M_mitra_bekerjasama` — **jangan** membuat baris pengajuan duplikat. Ingatkan pengguna terhadap daftar data kurang yang tercatat di `staging/missing_data_tracker.md`, lalu isikan kekurangannya jika datanya tersedia pada dokumen kerja sama resmi (atau hasil penelusuran).
       - Jika **belum ada pengajuan sebelumnya**: buat baris `T_pengajuan_kerjasama` baru (`INSERT`, `status_pengajuan=FINISHED`).
     - Isi semua tabel lain yang relevan (`T_mitra`, `T_person`, `M_afiliasi_person`, `T_dokumen_kerjasama` dengan default `status_laporkerma=BELUM`, `M_ruang_lingkup`, `M_mitra_bekerjasama`), serta tabel kegiatan (`T_kegiatan`, `M_kegiatan`, `M_IKU`, `T_output`, `M_unit_pelaksana`) kecuali memang tidak ada kegiatan (mis. MoU).
   - **Opsi 2 — Hanya Surat Pengajuan / Permohonan Kerja Sama / SPKSe / Info Awal WhatsApp** (belum ada naskah perjanjian resmi yang ditandatangani):
     - Isi hanya `T_pengajuan_kerjasama` dengan `status_pengajuan=ON PROCESS` beserta relasi pengajuannya (`T_mitra`, `T_person`, `M_afiliasi_person`, `M_mitra_bekerjasama`).
     - **Jangan** buat baris `T_dokumen_kerjasama`, `M_ruang_lingkup`, maupun tabel kegiatan (`T_kegiatan`, `M_kegiatan`, `M_IKU`, `T_output`, `M_unit_pelaksana`), dan **jangan** unggah file ke folder `2026/Scans`.
     - **Catat data yang belum tersedia di `staging/missing_data_tracker.md`:** Cantumkan `id_pengajuan`, `mitra` (`id_mitra`), `jenis_dokumen`, `link_pengajuan_kerjasama`, tautan file staging, dan daftar checklist field wajib/penting yang masih kosong atau perlu konfirmasi sesuai **Standar Kelengkapan Data** di bawah (abaikan kolom opsional seperti `kodepos`, `email`/`alamat` person, atau `telepon` penandatangan; termasuk data perjanjian yang menyusul saat dokumen resmi terbit). Jika pengguna sewaktu-waktu menanyakan data yang kurang, langsung laporkan dari `staging/missing_data_tracker.md` tanpa perlu mencari ulang dari tabel.
4. **Cek Data Eksisting & Referensi (WAJIB sebelum menyusun tabel):**
   - Jalankan `check categories` untuk mengambil daftar lengkap `N_unit`, `N_ruang_lingkup`, `N_IKU`, `N_kategori_mitra`, dan nilai kategori persis (case-sensitive).
   - Jalankan `check mitra "<nama>"` (dan baca baris lengkapnya di `data/T_mitra.tsv`) untuk mengecek:
     - **Reuse / Pengayaan (`UPDATE`) `T_mitra`:** jika mitra sudah ada di `T_mitra`, gunakan `id` yang sudah ada (jangan buat baris duplikat). Selalu periksa apakah ada kolom `T_mitra` yang berubah atau masih kosong (`alamat`, `email`, `telepon`, `kodepos`, `website`, `sub_kategori_mitra`, `profil`) dan dapat dilengkapi dari sumber (kop surat, SPKSe, dokumen resmi, atau WhatsApp). Jika ada yang dapat diisi/diperbarui, gunakan aksi **`UPDATE`** sambil mempertahankan nilai kolom eksisting lainnya (seperti `logo`); gunakan `REUSE` hanya jika tidak ada kolom yang bisa dilengkapi/diubah.
     - **Deteksi Overlap:** periksa apakah mitra masih memiliki PKS/Kontrak/PSM berstatus aktif (`ACTIVE`) dengan ruang lingkup/tanggal yang berpotensi tumpang tindih; tandai sebagai peringatan keras bila ditemukan.
     - **Deteksi Induk MoU:** untuk PKS/PSM/IA/Kontrak, periksa apakah mitra sudah memiliki `MOU` (`MOU_INDUK_CANDIDATE`) untuk diisikan/disarankan pada `T_dokumen_kerjasama.ref_dokumen_induk`, meskipun tidak disebutkan di PDF.
   - Jalankan `check person "<nama>"` untuk setiap penandatangan, PIC, inisiator, dan tim pelaksana agar memakai `T_person.id` dan `M_afiliasi_person.id` yang sudah ada bila cocok (`REUSE`, atau `UPDATE` jika gelar/kontak/jabatan perlu dilengkapi). Untuk baris baru (`INSERT`), buat ID 8 karakter hex huruf kecil (`secrets.token_hex(4)`).
5. **Klarifikasi Anomali Sebelum Membuat File Staging (WAJIB):**
   - Jika saat membaca dokumen atau mengecek data eksisting ditemukan anomali (mis. overlap PKS/PSM/Kontrak aktif, ketidakcocokan/ambiguitas kategori, perbedaan nama/nomor/tanggal antar sumber, status TTD belum jelas, atau data penting tidak konsisten/kosong), **hentikan proses dulu dan tanyakan ke pengguna sebelum membuat file `staging/<slug>.md`** (dan sebelum mengunggah file ke Google Drive jika anomali memengaruhi nama file atau folder tujuan).
6. **Aturan Kategori & Lingkup Kegiatan:**
   - **Case-sensitive:** semua nilai kategori (`N_ruang_lingkup`, `T_kegiatan.sub_kategori`, `T_mitra.sub_kategori_mitra`, `T_pengajuan_kerjasama.jenis_dokumen`, dll.) harus persis sama huruf besar/kecilnya dengan data di tabel.
   - **Kecocokan tidak pasti:** jika istilah di dokumen berbeda dari kategori di tabel, pilih kategori terdekat **dan cantumkan peringatan eksplisit** pada bagian catatan reviu agar pengguna memeriksanya.
   - **Default `status_laporkerma`:** Untuk semua ekstraksi data (Opsi 1), default nilai `T_dokumen_kerjasama.status_laporkerma` adalah `BELUM` (kecuali pengguna mengarahkan lain).
   - **Penambahan kegiatan (`T_kegiatan`, `T_output`, `M_kegiatan`, `M_IKU`, `M_unit_pelaksana`):**
     - `MOU` umumnya **tidak** menambah kegiatan.
     - `PKS` / `PSM` / `KONTRAK` / `RENCANA IMPLEMENTASI` bisa ditambah kegiatan atau tidak tergantung isi dokumen (termasuk SPKSe) serta arahan pengguna — berikan rekomendasi yang jelas saat reviu.
   - **Aturan `T_output`:** Hanya masukkan luaran berupa **`Karya Ilmiah`** dan **`Karya Terapan`** ke `T_output` (jangan masukkan video dokumentasi, foto, atau publikasi/liputan media sebagai baris `T_output`).
   - **Aturan `T_kegiatan.sasaran_kegiatan` & `T_kegiatan.indikator_kinerja` (Enum Baku LaporKerma):** Wajib diisi **tepat satu** nilai dropdown baku LaporKerma (bukan kalimat deskriptif bebas dan tidak boleh menggabungkan lebih dari satu indikator):
     - `sasaran_kegiatan`: `Meningkatnya kualitas dosen pendidikan tinggi` | `Meningkatnya kualitas kurikulum dan pembelajaran` | `Meningkatnya kualitas lulusan pendidikan tinggi` | `Meningkatnya program studi yang berkualitas`.
     - `indikator_kinerja`: `Dosen di luar kampus` | `Kemitraan Program Studi` | `Kesiapan kerja lulusan` | `Kualifikasi dosen` | `Mahasiswa di luar kampus` | `Penerapan riset dosen` | `Persentase Prodi bekerjasama dengan mitra`.
   - **Aturan Foto Kegiatan (`T_kegiatan.foto_kegiatan`):** Jika di bagian lampiran SPKSe tersedia foto/tautan dokumentasi kegiatan (termasuk gambar yang tertanam di Google Doc — dapat diekspor sebagai `application/zip` — maupun tautan dokumentasi), ambil cukup **1 foto kegiatan terbaik** (bukan logo), unggah ke folder `T_kegiatan_Images` (`1kR0pcQ7TVPKLs6mV4aM2bQy1I3CrV2SV`) dengan penamaan AppSheet `<id_kegiatan>.foto_kegiatan.<HHMMSS>.<ext>` (disarankan `.jpg` atau `.png`), lalu isikan nilai `T_kegiatan_Images/<nama_file>` pada kolom `T_kegiatan.foto_kegiatan`.
   - **Aturan Logo Mitra (`T_mitra.logo`):** Setiap menambah mitra baru (`T_mitra` `INSERT`) atau memperbarui mitra eksisting yang kolom `logo`-nya masih kosong (`T_mitra` `UPDATE`), gunakan gambar/logo dari pengguna bila tersedia. Jika pengguna tidak memberikan logo, carikan logo resmi mitra melalui internet (format `.png`/`.jpg` yang jelas dan resmi), unggah ke folder `T_mitra_Images` (`18qS1BV0mgXIBePZhRF4E5YlvIhDLx2NH`) dengan penamaan AppSheet `<id_mitra>.logo.<HHMMSS>.<ext>`, lalu isikan `T_mitra_Images/<nama_file>` pada kolom `T_mitra.logo`. Jika memang tidak ditemukan logo resmi mitra, kosongkan saja kolom `T_mitra.logo`.
   - **Standar Kelengkapan Data Mitra, Person, & `Data Mitra Lengkap` (Google Tasks):**
     - **`T_mitra`:**
       - `sub_kategori_mitra`: bantu isikan sesuai bidang/jenis mitra (gunakan kategori eksisting bila cocok, atau tambahkan sub-kategori singkat yang tepat).
       - `kodepos`: opsional / dapat diabaikan (tidak perlu dicatat sebagai data kurang bila tidak tersedia).
       - `website` dan `profil`: bantu carikan di internet secara ringkas dan faktual dari sumber resmi; jika tidak ada website, tidak apa-apa (tidak dianggap kurang).
     - **`T_person` & `M_afiliasi_person`:**
       - **PIC Mitra (`ref_pic_mitra`):** field wajib hanya **`nama`**, **`jabatan`**, dan **`telepon`** (`email` dan `alamat` opsional).
       - **Penandatangan Mitra (`ref_penandatangan_mitra`):** field wajib hanya **`nama`** dan **`jabatan`** (`email`, `telepon`, dan `alamat` opsional).
     - **Subtask `Data Mitra Lengkap` (Google Tasks `Drafting Dokumen`):** hanya mengacu pada kelengkapan data mitra (`T_mitra`) dan kontak/penandatangan mitra sesuai standar di atas — **data MoU atau dokumen perjanjian (`T_dokumen_kerjasama`, `M_ruang_lingkup`, dll.) TIDAK termasuk dalam syarat centang `Data Mitra Lengkap`.**
   - **Lokasi `link_pengajuan_kerjasama`:** Tautan dokumen pengajuan kerja sama (SPKSe / surat permohonan) wajib diisikan pada `T_pengajuan_kerjasama.link_pengajuan_kerjasama`, **bukan** pada `T_kegiatan` (kolom lama di Google Sheets `T_kegiatan` sudah *deprecated* dan tidak disinkronkan ke Firestore).
7. **Tulis File Staging Markdown (`staging/<slug>.md`):**
   - Tulis draf ekstraksi ke `staging/<slug>.md` dengan format standar `staging.py` (bagian `## Peringatan & Catatan Reviu`, dan tabel `## <TABLE_NAME>` berkolom pertama `_action` bernilai `REUSE`, `INSERT`, atau `UPDATE`).
   - Pada **Opsi 1**, jika dokumen berasal dari attach chat (tersimpan di `<appDataDir>\brain\<conversation-id>\.user_uploaded\`) atau file lokal dan belum ada di subfolder Drive `2026/Scans` sesuai jenis dokumennya (serta folder `Lap_Kegiatan/2026` untuk laporan kegiatan PDF), unggah file PDF tersebut terlebih dahulu ke subfolder Drive yang sesuai dengan `.venv\Scripts\python.exe -m data_kerjasama.cli drive upload "<local_path>" --folder-id <subfolder_id_sesuai_jenis_dokumen> --name "<nama_file_standar>"`, lalu langsung isikan tautan Drive (`webViewLink`) hasil upload ke kolom `T_dokumen_kerjasama.link_dokumen` (atau `T_kegiatan.link_laporan_kegiatan` untuk laporan kegiatan) tanpa menunggu `PENDING_UPLOAD`.
   - **Konvensi Shortlink Laporan Pelaksanaan Kerja Sama:** Gunakan Linktree shortener (`https://tr.ee/links`) dengan pola slug `tr.ee/pks<YEAR>-<NUMBER>` (tautan dokumen perjanjian) dan `tr.ee/dok<YEAR>-<NUMBER>` (tautan folder dokumentasi kegiatan). Jangan memakai `polnep.link`; jika PDF laporan masih memuat `polnep.link` atau tautan bukti tambahan lainnya, timpa/hapus sebelum diunggah ke `Lap_Kegiatan/2026`.
   - Di bawah setiap tabel staging yang memuat ID referensi (`kategori_mitra`, `ref_unit_polnep`, `ref_ruang_lingkup`, `ref_IKU`, `ref_penandatangan`, `ref_mitra`, dll.), wajib cantumkan catatan singkat pemetaan `ID -> nama/keterangan kategori` (baris non-`|` aman diabaikan parser `staging.py`) agar pengguna dapat langsung memverifikasi kategori saat mereviu file Markdown.
   - Di dalam tabel staging, tanggal wajib ISO `YYYY-MM-DD`; di penjelasan chat, tampilkan tanggal sebagai `dd-MMM-YYYY`.
   - Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli staging validate staging/<slug>.md` sebelum menyerahkan ke pengguna.
8. **Reviu & Persetujuan Pengguna (WAJIB sebelum sync):**
   - Sajikan ringkasan temuan, seluruh peringatan (overlap PKS, kandidat induk MoU, ketidakcocokan kategori, saran ada/tidaknya kegiatan), dan tautan ke `staging/<slug>.md` agar pengguna bisa langsung mengedit file tersebut jika perlu.
   - **Buka diskusi reviu dan selalu tanyakan secara eksplisit apakah data sudah siap untuk di-sync ke semuanya** (Drive, Google Sheets, TSV, dan Firestore).
   - **Jangan** jalankan `staging apply` sebelum pengguna memberi konfirmasi siap sync. Setelah pengguna menyetujui (dan selesai mengedit jika ada perubahan), jalankan:
     - `.venv\Scripts\python.exe -m data_kerjasama.cli staging validate staging/<slug>.md`
     - `.venv\Scripts\python.exe -m data_kerjasama.cli staging apply staging/<slug>.md`
   - **Pembersihan & Pemindahan File Antrean pasca-sync:** Setelah `staging apply` selesai dan berhasil tanpa error:
     - Jika file PDF sumber pada **Opsi 1** berasal dari folder antrean `Dok Belum di Input` (`1F1xB-F8qIIgIzodJRBI_NpZYIvOZyMqn`), pindahkan file PDF tersebut dari `Dok Belum di Input` ke subfolder kategori yang sesuai di `2026/Scans` (`1. MoU`, `2. PKS`, `3. PSM`, `4. IA`, atau `5. Perjanjian Kerja`; atau `2025/Scans` bila dokumen tahun 2025) — File ID dan `link_dokumen` di database tetap sama.
     - Hapus file `staging/<slug>.md` serta file unduhan sementara terkait di `staging/downloads/` (jika ada) agar tidak menumpuk. File sumber asli milik pengguna di luar repo (mis. di `Documents` atau `My Drive`) **tidak** boleh dihapus.
     - **Pemutakhiran `staging/missing_data_tracker.md`:** Untuk Opsi 1 yang menutup/melengkapi pengajuan dari tracker, hapus item yang sudah lengkap dari `staging/missing_data_tracker.md`; jika seluruh item di `staging/missing_data_tracker.md` sudah lengkap, tawarkan kepada pengguna untuk menghapus file tracker tersebut. Untuk Opsi 2, pertahankan entri di `staging/missing_data_tracker.md` (jangan dihapus saat pembersihan file staging pengajuan).
   - **Sinkronisasi Google Tasks pasca-sync:** Setelah `staging apply` selesai dan berhasil tanpa error, perbarui Google Tasks list `Drafting Dokumen` (`.venv\Scripts\python.exe -m data_kerjasama.cli tasks list "Drafting Dokumen" --all`):
     - **Opsi 1:** Cari task mitra terkait di `Drafting Dokumen`, lalu tandai subtask selesai via `tasks done "Drafting Dokumen" <subtask_id>` untuk `Database (KSP App)` (serta `Surat Permohonan Kerja Sama (SPKSe)`, `Scan Dokumen`, `Laporan Kegiatan`, atau `Data Mitra Lengkap` bila sudah terpenuhi dan masih `[ ]`).
     - **Opsi 2 (Pengajuan baru):** Cek apakah task mitra sudah ada di `Drafting Dokumen`; jika sudah ada, perbarui metadata di `notes` (`Status: In progress`, `Kegiatan`, `PIC Polnep`) dan tandai subtask `Surat Permohonan Kerja Sama (SPKSe)` selesai. Jika belum ada, buat task baru lengkap dengan 13 subtask standar via `tasks add "Drafting Dokumen" "<[Jenis] Nama Mitra>" --with-checklist --notes "..."`. (Jika hasil pencarian ambigu atau tidak ditemukan saat update, laporkan ke pengguna sebelum mengubah/membuat entri.)
