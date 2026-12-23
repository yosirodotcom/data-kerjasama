---
name: otomasi-laporkerma
description: >-
  Alur standar otomasi pelaporan dokumen kerja sama ke portal LaporKerma Kemdiktisaintek
  melalui chat: mengecek antrean dokumen yang status_laporkerma masih BELUM,
  mengisikan form LaporKerma satu per satu lewat Selenium (sumber PDF dari Google Drive),
  serta memperbarui status_laporkerma ke Google Sheets, TSV lokal, dan Cloud Firestore.
  Gunakan skill ini saat pengguna meminta daftar/antrean LaporKerma, ingin mengisi
  LaporKerma otomatis, atau memanggil "otomasi laporkerma".
---

# Otomasi LaporKerma

Alur standar setiap kali pengguna meminta cek antrean atau pengisian data ke portal LaporKerma (`https://laporankerma.kemdiktisaintek.go.id/`):

1. **Referensi Folder Google Drive:**
   - **Dokumen Perjanjian (Root):** `1nh_SCZHn-LIxrst4LAHfvb9o1Ez8PJha`
   - **Laporan Kegiatan:** `1ikFfGdzcrjMEGsenWXG7g5sqONQqo-R9`
   - Bot mengambil file PDF langsung dari Google Drive (`T_dokumen_kerjasama.link_dokumen`, dengan fallback pencarian Drive berdasarkan nomor dokumen), **bukan** dari folder lokal.

2. **Tampilkan Antrean Dokumen Pending:**
   - Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma list` (atau tambah `--include-empty --min-year 2025` jika pengguna meminta data lama yang statusnya masih kosong).
   - Sajikan hasilnya kepada pengguna dalam tabel Markdown yang rapi dengan format tanggal wajib `dd-MMM-YYYY` (mis. `21-Okt-2026`).
   - Tanyakan dokumen mana (`doc_id` / nomor dokumen) yang ingin diisikan terlebih dahulu (atau langsung lanjutkan jika pengguna sudah menyebutkan dokumennya).

3. **Sesi Chrome Persisten & Pengisian Form Satu per Satu:**
   - Jika perlu memeriksa kelengkapan field sebelum mengisi, jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma show <doc_id>`.
   - **Buka Chrome persisten (1x di awal sesi):** Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma login` sebagai background daemon (`IsDaemon: true`) agar Chrome terbuka di port debug `9222` menggunakan profil `chrome_profile/`. Minta pengguna login manual sekali di jendela Chrome tersebut dan **jangan tutup jendelanya** agar bisa dipakai berulang untuk dokumen berikutnya tanpa login ulang.
   - **Isi form & deteksi simpan otomatis:** Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma fill <doc_id>` dengan `NotificationTimeoutSeconds: 900`. Bot otomatis menempel ke Chrome persisten pada port `9222`, mengisi form di jendela tersebut tanpa menutup Chrome, lalu memantau redirect URL dari `/kerma/kerma/form` ke `/kerma/kerma` setelah pengguna mengklik **Simpan**. Secara default `laporkerma fill` **tidak** menambahkan mitra baru bila autofill Select2 mitra tidak menemukan data; hanya tambahkan flag `--add-mitra` jika pengguna meminta secara eksplisit di prompt. Apabila **Program Studi** (mis. prodi PSDKU) tidak ditemukan di Select2 LaporKerma, bot otomatis melakukan fallback ke level **Jurusan** (`N_unit.jurusan`). Khusus saat pengisian LaporKerma, apabila **PIC** (baik pihak **POLNEP** maupun **Mitra**) kosong di database, bot otomatis mengisi nama & jabatan **Penandatangan** sebagai PIC tanpa mengubah data di database.
   - Jika Chrome belum login saat `fill` dijalankan pada jendela baru, bot juga menunggu login manual langsung di Chrome tersebut.
   - **Jika mitra belum terdaftar (`exit code 2` / `[MITRA_NOT_FOUND]`):** sebelum berhenti, bot otomatis mencoba hingga **5 alternatif variasi nama mitra** di Select2 (nama asli, tanpa tanda kurung, akronim + wilayah, tanpa prefix/suffix badan hukum, dll.). Jika kelimanya tetap tidak ditemukan, bot berhenti tanpa menunggu Simpan sambil membiarkan form tetap terbuka di Chrome. **Langsung tawarkan** kepada pengguna di chat apakah ingin menambahkan mitra yang belum terdaftar tersebut sekarang juga. Jika pengguna setuju, jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma add-mitra <doc_id>` (`NotificationTimeoutSeconds: 900`) pada form Chrome yang sedang terbuka (tanpa mengisi ulang dari awal), yang otomatis menambahkan mitra, memilihnya di Select2, menunggu Simpan, mengunggah Laporan Kegiatan bila ada, lalu menjalankan `mark-done`.
   - **Hentikan bot lewat chat tanpa menutup Chrome:** Jika pengguna meminta menghentikan/menjeda bot lewat chat saat `laporkerma fill` / `add-mitra` sedang berjalan, hentikan **hanya** task `fill`/`add-mitra` melalui `manage_task(Action="kill", TaskId=...)` dan **jangan** mematikan daemon `laporkerma login` agar jendela Chrome persisten tetap terbuka.
   - Setelah log menunjukkan `Pengisian form selesai ...` / `Menunggu Anda mengklik Simpan di Chrome`, sampaikan singkat ke pengguna bahwa form sudah terisi (beserta catatan field yang perlu dicek/dilengkapi bila ada), minta pengguna memeriksa dan langsung klik **Simpan** di Chrome tanpa perlu konfirmasi ulang di chat, lalu hentikan turn untuk menunggu notifikasi selesai dari task latar belakang.

4. **Reviu Manual, Simpan & Unggah Laporan Kegiatan Otomatis:**
   - `laporkerma fill` **tidak** menekan tombol Simpan/Submit dokumen utama secara otomatis.
   - Pengguna cukup:
     1. Memeriksa kembali isian form dokumen utama.
     2. Mengklik **Simpan** langsung di jendela Chrome.
     3. Membiarkan jendela Chrome tetap terbuka jika masih ingin lanjut ke dokumen berikutnya (hanya tutup Chrome bila seluruh sesi pelaporan hari ini sudah selesai).
   - Pengguna **tidak perlu lagi memberi konfirmasi manual** di chat:
     - Jika setelah klik **Simpan** muncul peringatan merah gagal simpan (`.alert-danger`, misalnya *"Instansi Pihak 1# tidak teridentifikasi."*), bot otomatis mendeteksi `[SAVE_ERROR]` dan mengisi ulang form secara otomatis dari awal (maksimal 2 kali percobaan ulang).
     - Begitu redirect `/kerma/kerma` terdeteksi (`[SAVED]`):
     - **Verifikasi Link Laporan Kegiatan (WAJIB sebelum unggah):** Pastikan seluruh tautan/link di dalam PDF Laporan Kegiatan aktif dan dapat diakses; jika ada tautan yang belum aktif/tidak dapat diakses, buatkan shortlink aktif menggunakan **Linktree (`linktr.ee` / `tr.ee`)** dan perbarui PDF-nya terlebih dahulu sebelum diunggah.
     - Bot otomatis mengecek apakah terdapat PDF **Laporan Kegiatan** di Google Drive (`T_kegiatan.link_laporan_kegiatan` atau folder `1ikFfGdzcrjMEGsenWXG7g5sqONQqo-R9`). Jika ditemukan, bot otomatis mengklik tombol **Detail** pada baris ke-1 tabel `/kerma/kerma`, mengunggah file ke panel `LAPORAN` tab `Upload`, dan menekan **Simpan** (`[LAPORAN_SAVED]`). Jika tidak ada laporan kegiatan di Drive, langkah ini otomatis dilewati.
     - Setelah itu, `laporkerma fill` otomatis menjalankan pembaruan `status_laporkerma = SUDAH` ke **Google Sheets**, **TSV lokal (`data/*.tsv`)**, dan **Cloud Firestore**.

5. **Sinkronisasi Google Tasks & Tampilkan Antrean Terbaru (WAJIB setelah `[SAVED]`):**
   - Begitu task `laporkerma fill` selesai dengan status tersimpan (`[SAVED]`), langsung cari task mitra terkait di Google Tasks list `Drafting Dokumen` (`.venv\Scripts\python.exe -m data_kerjasama.cli tasks list "Drafting Dokumen" --all`), lalu tandai subtask `LaporKerma` selesai via `tasks done "Drafting Dokumen" <subtask_id>` (dan subtask `LaporKerma Kegiatan` bila log menunjukkan `[LAPORAN_SAVED]` atau laporan kegiatan di LaporKerma juga telah diunggah). Jika hasil pencarian ambigu atau tidak ditemukan, laporkan ke pengguna sebelum mengubah.
   - Cadangan: jika `--no-wait-save` dipakai atau batas waktu tunggu simpan (`--save-timeout`) tercapai padahal pengguna sudah menyimpan, jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma mark-done <doc_id>`.
   - Laporkan ringkasan hasil sinkronisasi, jalankan ulang `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma list`, tampilkan kembali **tabel Markdown terbaru** daftar dokumen yang masih berstatus `BELUM` (dengan format tanggal `dd-MMM-YYYY`) agar pengguna tidak perlu menggulir ke atas, lalu tanyakan dokumen mana yang ingin diisikan berikutnya.
