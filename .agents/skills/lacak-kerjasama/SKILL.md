---
name: lacak-kerjasama
description: >-
  Pelacakan lintas 4 sumber (Database Kerja Sama, SPKSe Google Drive, Notion Unit
  Kerja Sama, dan WhatsApp MCP) untuk mengetahui pengajuan, riwayat, atau status
  kerja sama atas nama dosen/PIC/person maupun mitra tertentu. Gunakan skill ini
  saat pengguna menanyakan apakah seseorang atau suatu mitra pernah/sedang
  mengajukan kerja sama, atau meminta rekap status pengajuan kerja sama.
---

# Pelacakan Kerja Sama Lintas 4 Sumber

Setiap kali pengguna menanyakan riwayat, pengajuan, atau status kerja sama untuk **nama person (dosen/PIC/penandatangan)** atau **nama mitra**, **WAJIB** periksa keempat sumber berikut secara lengkap (jangan berhenti di 2 atau 3 sumber):

1. **Database Kerja Sama & SPKSe Google Drive (via CLI `check trace`)**
   Jalankan perintah berikut di terminal:
   ```powershell
   .venv\Scripts\python.exe -m data_kerjasama.cli check trace "<nama>" [--alias "<ejaan_lain>"]
   ```
   Perintah ini otomatis memeriksa:
   - **`T_person` & seluruh peran terkait** (`Inisiator`, `PIC Mitra`, `Penandatangan Mitra`, `Penandatangan Polnep`, `PIC Kegiatan`, dan `Tim Pelaksana` di `M_unit_pelaksana`), serta pencocokan `T_mitra`.
   - **Folder SPKSe di Google Drive** (`1GtFWliU7r3d-8WNDVISBP_-k5q8Tn8ed` dan subfolder tahun seperti `2026` / `1Cf5Ns10T7Oj8MbxfRwJipuu6wEvzCSyb`, kecuali `Bin`) melalui `fullText search`, lalu mengekspor isi Google Docs kandidat untuk mendeteksi apakah dokumen masih berupa **`TEMPLATE KOSONG`** atau sudah **`TERISI`** (beserta `Pemohon`, `Mitra`, `Kegiatan`, dan perkiraan peran).
   - Jika ejaan nama bervariasi (mis. `Aditya` vs `Adithya`), sertakan `--alias` jika perlu.

2. **Notion `Unit Kerja Sama` (via Notion MCP)**
   - Panggil `notion-search` dengan `page_url: "https://app.notion.com/p/46f9795426f54cfa9893be709f6fb07e"` untuk kata kunci nama/mitra (dan varian ejaannya).
   - Untuk setiap halaman yang ditemukan (mis. di database `Dokumen Kerja Sama` atau `Penawaran Kerja Sama`), panggil `notion-fetch` untuk membaca `Status`, `Jenis`, `Kegiatan`, `Inisiasi`, `PIC Polnep`, checklist (`SPKSe`, `Drafting`, `Data Mitra Lengkap`, `KSP App`, `LaporKerma`), tanggal pembuatan/edit, dan log kerjaan.

3. **WhatsApp (via WhatsApp MCP `whatsapp`)**
   - Panggil `search_contacts` dan `list_chats` untuk mencari kontak/ruang chat terkait.
   - Panggil `search_messages` untuk kata kunci nama/mitra di seluruh percakapan (termasuk pesan dari orang lain yang menyebut nama tersebut).
   - Panggil `list_messages` / `get_message_context` pada chat relevan untuk melihat percakapan terkini dan apakah ada chat/pertanyaan yang belum dibalas.

4. **Sintesis & Penyajian Hasil (Wajib Rapi & Akurat)**
   - Sajikan hasil terstruktur menjadi **4 bagian sumber** (`Database Kerja Sama`, `SPKSe Google Drive`, `Notion Unit Kerja Sama`, `WhatsApp`).
   - Format seluruh tanggal menggunakan **`dd-MMM-YYYY`** (singkatan bulan Indonesia 3 huruf: `Jan`, `Feb`, `Mar`, `Apr`, `Mei`, `Jun`, `Jul`, `Agt`, `Sep`, `Okt`, `Nov`, `Des`).
   - Tambahkan bagian **`Kesenjangan / Tindak Lanjut Antar Sumber`** untuk menyoroti temuan lintas sumber, misalnya:
     - Kartu Notion berstatus `Stagnan` namun SPKSe di Drive masih `TEMPLATE KOSONG`.
     - SPKSe sudah terisi penuh tetapi belum ada kartu di Notion atau belum masuk ke Database Kerja Sama.
     - Seseorang tercatat di `M_unit_pelaksana` / tim pelaksana SPKSe yang diajukan oleh pemohon lain.
     - Adanya pesan WhatsApp terkait yang masih menunggu balasan.
