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

3. **Pratinjau & Pengisian Form Satu per Satu:**
   - Jika perlu memeriksa kelengkapan field sebelum mengisi, jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma show <doc_id>`.
   - Jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma fill <doc_id>`.
   - **Penanganan sesi login / reCAPTCHA:** Jika Chrome belum login atau terkena reCAPTCHA, jalankan `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma login`, minta pengguna login manual sekali di jendela Chrome yang terbuka, lalu tutup jendela Chrome bot tersebut dan jalankan ulang `laporkerma fill <doc_id>`.

4. **Reviu Manual & Simpan di Portal LaporKerma:**
   - `laporkerma fill` **tidak** menekan tombol Simpan/Submit secara otomatis.
   - Setelah form terisi, ingatkan pengguna untuk:
     1. Memeriksa kembali isian form (serta mengunggah laporan kegiatan dari Drive bila diperlukan).
     2. Mengklik **Simpan** langsung di jendela Chrome.
     3. Menutup jendela Chrome bot sebelum memproses dokumen berikutnya (agar profil `chrome_profile/` tidak terkunci).
     4. Memberi konfirmasi di chat bahwa dokumen sudah berhasil disimpan di portal LaporKerma.

5. **Pembaruan Status di Semua Tempat (WAJIB setelah konfirmasi):**
   - Setelah pengguna mengonfirmasi dokumen sudah disimpan di LaporKerma, jalankan:
     `.venv\Scripts\python.exe -m data_kerjasama.cli laporkerma mark-done <doc_id>`
   - Perintah ini memperbarui `T_dokumen_kerjasama.status_laporkerma` menjadi `SUDAH` di **Google Sheets**, menarik ulang ke **TSV lokal (`data/*.tsv`)**, dan mendorong perubahan ke **Cloud Firestore**.
   - Laporkan ringkasan hasil sinkronisasi, lalu tanyakan apakah ingin melanjutkan ke dokumen berikutnya.
