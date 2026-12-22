"""Selenium automation and Drive-backed PDF handling for LaporKerma."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import pymupdf as fitz
import requests
from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

from data_kerjasama.config import (
    DRIVE_LAPORAN_KEGIATAN_FOLDER_ID,
    LAPORKERMA_CHROME_PROFILE_DIR,
    LAPORKERMA_DEBUG_PORT,
    LAPORKERMA_TEMP_DIR,
)
from data_kerjasama.drive_client import DriveClient, parse_file_id

LAPORKERMA_LOGIN_URL = "https://laporankerma.kemdiktisaintek.go.id/auth/login"
LAPORKERMA_FORM_URL = "https://laporankerma.kemdiktisaintek.go.id/kerma/kerma/form"
DEFAULT_ALAMAT_POLNEP = (
    "Jalan Jenderal Ahmad Yani, Bansir Laut, Pontianak Tenggara, "
    "Kota Pontianak, Kalimantan Barat 78124"
)
DEFAULT_JABATAN_PIC_POLNEP = "Dosen"
_TARGET_PDF_BYTES = 1.95 * 1024 * 1024
_MAX_PDF_BYTES = 2.0 * 1024 * 1024
_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"


def to_xpath_literal(s: Any) -> str:
    """Safely escape strings for XPath expressions."""
    s_str = str(s)
    if "'" not in s_str:
        return f"'{s_str}'"
    if '"' not in s_str:
        return f'"{s_str}"'
    parts = s_str.split("'")
    return "concat(" + ", \"'\", ".join(f"'{p}'" for p in parts) + ")"


def extract_doc_id_and_year(doc_number: str | None) -> tuple[str | None, str | None]:
    """Extract leading doc number and 4-digit year from Nomor_Dokumen."""
    if doc_number is None:
        return None, None
    doc_str = str(doc_number).strip()
    if not doc_str or doc_str.lower() == "nan" or "/" not in doc_str:
        return None, None

    parts = [p.strip() for p in doc_str.split("/")]
    doc_id = parts[0] if parts and parts[0] else None
    rest = "/".join(parts[1:])
    year_matches = re.findall(r"\b(20\d{2})\b", rest)
    doc_year = year_matches[-1] if year_matches else None

    if not doc_id or not doc_year:
        return None, None
    return doc_id, doc_year


def check_single_shortlink(url: str, timeout: int = 8) -> tuple[bool, str]:
    """Check whether a polnep.link shortlink resolves cleanly with HTTP 200."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.get(
            url, headers=headers, timeout=timeout, allow_redirects=True, stream=True
        )
        try:
            status_code = resp.status_code
            final_url = resp.url or ""
        finally:
            resp.close()

        final_host = (urlparse(final_url).netloc or "").lower()
        if status_code != 200:
            return False, f"Broken Link (HTTP {status_code})"
        if final_host in ("polnep.link", "www.polnep.link"):
            return False, "Broken Link (Mental ke halaman utama polnep.link)"
        return True, "Sukses Terbuka"
    except requests.Timeout:
        return False, "Broken Link (Timeout)"
    except requests.RequestException as e:
        return False, f"Broken Link ({type(e).__name__})"


def check_polnep_shortlinks(doc_number: str | None, timeout: int = 8) -> dict[str, Any]:
    """Check POLNEP pks/dok shortlinks for the given document number."""
    doc_id, doc_year = extract_doc_id_and_year(doc_number)
    if not doc_id or not doc_year:
        return {"doc_id": None, "doc_year": None, "results": []}

    urls = [
        f"https://polnep.link/pks{doc_year}-{doc_id}",
        f"https://polnep.link/dok{doc_year}-{doc_id}",
    ]
    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(
            executor.map(lambda u: check_single_shortlink(u, timeout=timeout), urls)
        )

    results = [(url, ok, detail) for url, (ok, detail) in zip(urls, statuses)]
    return {"doc_id": doc_id, "doc_year": doc_year, "results": results}


def _sanitize_pdf_filename(name: str, fallback: str = "document") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", name).strip() or fallback
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned


def _clean_int_str(raw: Any) -> str:
    text = str(raw).replace(",", "").strip()
    if not text:
        return ""
    try:
        return str(int(float(text)))
    except ValueError:
        return str(raw).strip()


_LEGAL_PREFIX_RE = re.compile(r"^(?:PT|CV|UD|Yayasan|Koperasi)\.?\s+", re.IGNORECASE)
_LEGAL_SUFFIX_RE = re.compile(r"(?:,?\s*\b(?:Persero|Tbk)\.?)+$", re.IGNORECASE)
_PAREN_GROUP_RE = re.compile(r"\s*\(([^)]+)\)\s*")


def _collapse_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" ,.-")


def _generate_mitra_search_variants(mitra_name: str, max_attempts: int = 5) -> list[str]:
    """Generate up to max_attempts distinct Select2 search variants for a mitra name."""
    raw = _collapse_spaces(mitra_name)
    if not raw:
        return []

    candidates: list[str] = [raw]
    without_parens = _collapse_spaces(_PAREN_GROUP_RE.sub(" ", raw))
    if without_parens:
        candidates.append(without_parens)

    paren_match = _PAREN_GROUP_RE.search(raw)
    if paren_match:
        inner = _collapse_spaces(paren_match.group(1))
        before = _collapse_spaces(raw[: paren_match.start()])
        after = _collapse_spaces(raw[paren_match.end() :])
        if inner and after:
            candidates.append(_collapse_spaces(f"{inner} {after}"))

    stripped_base = without_parens or raw
    no_legal = _LEGAL_PREFIX_RE.sub("", stripped_base)
    no_legal = _LEGAL_SUFFIX_RE.sub("", no_legal)
    no_legal = _collapse_spaces(no_legal)
    if no_legal:
        candidates.append(no_legal)

    if paren_match:
        parens_removed_keep_text = _collapse_spaces(raw.replace("(", " ").replace(")", " "))
        if parens_removed_keep_text:
            candidates.append(parens_removed_keep_text)

    unique: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        key = cand.casefold()
        if not key or key in seen:
            continue
        if key != raw.casefold() and len(cand.split()) < 2 and len(cand) < 6:
            continue
        seen.add(key)
        unique.append(cand)
        if len(unique) >= max_attempts:
            break
    return unique


_MITRA_STOPWORDS = frozenset(
    {
        "pt",
        "cv",
        "ud",
        "persero",
        "tbk",
        "yayasan",
        "koperasi",
        "dan",
        "di",
        "ke",
        "dari",
        "yang",
        "of",
        "the",
        "and",
    }
)


def _tokenize_mitra_text(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _MITRA_STOPWORDS]


def _is_mitra_option_match(mitra_name: str, option_text: str) -> bool:
    """Validate that a Select2 option matches the target mitra name and location."""
    raw = _collapse_spaces(mitra_name)
    opt_tokens = set(_tokenize_mitra_text(option_text))
    if not raw or not opt_tokens:
        return False

    paren_match = _PAREN_GROUP_RE.search(raw)
    if paren_match:
        inner_tokens = _tokenize_mitra_text(paren_match.group(1))
        after_tokens = _tokenize_mitra_text(raw[paren_match.end() :])
        if inner_tokens and after_tokens:
            acronym_loc = set(inner_tokens + after_tokens)
            if acronym_loc.issubset(opt_tokens):
                return True
    else:
        after_tokens = []

    without_parens = _collapse_spaces(_PAREN_GROUP_RE.sub(" ", raw))
    core_tokens = _tokenize_mitra_text(without_parens or raw)
    if not core_tokens:
        return False

    if core_tokens[-1] not in opt_tokens:
        return False
    if after_tokens and not set(after_tokens).issubset(opt_tokens):
        return False

    matched = sum(1 for t in core_tokens if t in opt_tokens)
    threshold = 1.0 if len(core_tokens) <= 2 else 0.75
    return (matched / len(core_tokens)) >= threshold


def _is_debug_chrome_running(port: int) -> bool:
    """Return True if a Chrome instance is listening on the DevTools port."""
    try:
        resp = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=1.5)
        return resp.status_code == 200
    except Exception:
        return False


def _find_chrome_executable() -> str:
    """Locate the local Google Chrome executable on Windows/PATH."""
    candidates: list[Path] = []
    for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.getenv(env_key)
        if base:
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
    for path in candidates:
        if path.is_file():
            return str(path)
    which_chrome = shutil.which("chrome") or shutil.which("chrome.exe") or shutil.which("google-chrome")
    if which_chrome:
        return which_chrome
    raise FileNotFoundError(
        "Google Chrome (chrome.exe) tidak ditemukan. Pastikan Chrome sudah terpasang."
    )


class LaporKermaBot:
    """Non-headless Chrome Selenium bot for filling LaporKerma forms."""

    def __init__(
        self,
        user_data_dir: Path | None = None,
        temp_dir: Path | None = None,
        debug_port: int = LAPORKERMA_DEBUG_PORT,
        log_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.driver: webdriver.Chrome | None = None
        self.user_data_dir = Path(user_data_dir or LAPORKERMA_CHROME_PROFILE_DIR)
        self.temp_dir = Path(temp_dir or LAPORKERMA_TEMP_DIR)
        self.debug_port = debug_port
        self._attached_to_existing = False
        self.log_callback = log_callback
        self.last_missing_mitras: list[str] = []

    def log(self, message: str) -> None:
        if self.log_callback:
            self.log_callback(message)
        else:
            print(message, flush=True)

    def cleanup_temp_files(self) -> None:
        """Delete previous temporary PDFs inside staging/laporkerma_tmp."""
        if not self.temp_dir.exists():
            return
        for item in self.temp_dir.iterdir():
            if item.is_file():
                try:
                    item.unlink()
                except Exception as exc:
                    self.log(f"Gagal menghapus file sementara {item.name}: {exc}")

    def close_driver(self) -> None:
        if self.driver:
            if not self._attached_to_existing:
                try:
                    self.driver.quit()
                except Exception:
                    pass
            self.driver = None
            self._attached_to_existing = False

    def launch_persistent_browser(self, open_url: str = LAPORKERMA_LOGIN_URL) -> None:
        """Launch a persistent Chrome window with remote debugging enabled."""
        if _is_debug_chrome_running(self.debug_port):
            self.log(
                f"Chrome persisten sudah berjalan di port {self.debug_port}. "
                "Silakan gunakan jendela Chrome yang terbuka; tidak perlu ditutup antar dokumen."
            )
            return

        chrome_exe = _find_chrome_executable()
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.log(
            f"Membuka Chrome persisten di port {self.debug_port} dengan profil: {self.user_data_dir}"
        )
        proc = subprocess.Popen(
            [
                chrome_exe,
                f"--remote-debugging-port={self.debug_port}",
                f"--user-data-dir={self.user_data_dir}",
                "--start-maximized",
                "--no-first-run",
                "--no-default-browser-check",
                open_url,
            ]
        )
        self.log(
            "Chrome persisten terbuka. Silakan login secara manual 1x (dan selesaikan reCAPTCHA). "
            "JANGAN tutup jendela Chrome ini setelah login agar pengisian dokumen berikutnya langsung lanjut tanpa login ulang."
        )
        proc.wait()
        self.log("Jendela Chrome persisten telah ditutup.")

    def wait_until_closed(self, poll_interval: float = 1.5) -> None:
        """Keep the process alive until the user closes the Chrome window."""
        if not self.driver:
            return
        self.log("Menunggu jendela Chrome ditutup oleh pengguna...")
        try:
            while True:
                try:
                    if not self.driver.window_handles:
                        break
                except Exception:
                    break
                time.sleep(poll_interval)
        except KeyboardInterrupt:
            pass
        finally:
            self.close_driver()
            self.log("Jendela Chrome telah ditutup.")

    def setup_driver(self, detach: bool = True) -> None:
        """Initialize Chrome WebDriver with persistent bot profile."""
        if self.driver:
            try:
                _ = self.driver.title
                self.log("Driver sudah aktif. Menggunakan sesi yang ada.")
                return
            except Exception:
                self.log("Driver lama tidak merespons. Memulai ulang...")
                self.driver = None

        if _is_debug_chrome_running(self.debug_port):
            self.log(
                f"Menyambungkan ke Chrome persisten yang sudah terbuka (127.0.0.1:{self.debug_port})..."
            )
            attach_options = webdriver.ChromeOptions()
            attach_options.page_load_strategy = "eager"
            attach_options.add_experimental_option(
                "debuggerAddress", f"127.0.0.1:{self.debug_port}"
            )
            try:
                service = ChromeService(ChromeDriverManager().install())
                self.driver = webdriver.Chrome(service=service, options=attach_options)
            except Exception as wdm_exc:
                self.log(
                    f"webdriver-manager gagal ({wdm_exc}), mencoba Selenium Manager bawaan..."
                )
                self.driver = webdriver.Chrome(options=attach_options)
            self._attached_to_existing = True
            if self.driver.window_handles:
                self.driver.switch_to.window(self.driver.window_handles[-1])
            self.log("Berhasil terhubung ke jendela Chrome persisten.")
            return

        self._attached_to_existing = False
        self.log("Menyiapkan Chrome driver dengan profil LaporKerma...")
        options = webdriver.ChromeOptions()
        options.add_argument("--start-maximized")
        options.page_load_strategy = "eager"
        if detach:
            options.add_experimental_option("detach", True)

        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.log(f"Menggunakan profil bot: {self.user_data_dir}")
        options.add_argument(f"--user-data-dir={self.user_data_dir}")

        try:
            try:
                service = ChromeService(ChromeDriverManager().install())
                self.driver = webdriver.Chrome(service=service, options=options)
            except Exception as wdm_exc:
                self.log(
                    f"webdriver-manager gagal ({wdm_exc}), mencoba Selenium Manager bawaan..."
                )
                self.driver = webdriver.Chrome(options=options)
            self.log("Chrome driver siap.")
        except Exception as exc:
            err_str = str(exc).lower()
            if (
                "user data directory is already in use" in err_str
                or "devtoolsactiveport" in err_str
                or "failed to start" in err_str
            ):
                self.log(
                    "PERHATIAN: Profil Chrome gagal dibuka karena sedang dipakai jendela Chrome bot lain. "
                    "Harap TUTUP jendela Chrome bot tersebut terlebih dahulu, lalu coba lagi."
                )
            else:
                self.log(f"Gagal menyiapkan Chrome driver: {exc}")
            raise

    def _download_drive_file(
        self, file_id: str, drive_client: DriveClient, *, label: str = "PDF"
    ) -> Path:
        """Download or export a Drive file by ID into temp_dir."""
        meta = drive_client.get_file_metadata(file_id)
        name = _sanitize_pdf_filename(meta.get("name") or file_id, file_id)
        mime = meta.get("mimeType") or ""
        dest = self.temp_dir / name

        self.log(f"Mengunduh {label} dari link Drive ({file_id}): {name}")
        if mime == _GOOGLE_DOC_MIME:
            data = drive_client.export_google_doc(
                file_id, mime_type="application/pdf"
            )
            dest.write_bytes(data)
        else:
            drive_client.download_file(file_id, dest)
        return dest

    def resolve_and_download_pdf(
        self, record: dict[str, Any], drive_client: DriveClient
    ) -> Path | None:
        """Download source PDF strictly from Google Drive into temp_dir."""
        self.cleanup_temp_files()
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        link_dokumen = str(record.get("link_dokumen", "")).strip()
        nomor_dokumen = str(record.get("Nomor_Dokumen", "")).strip()

        if link_dokumen:
            try:
                file_id = parse_file_id(link_dokumen)
                return self._download_drive_file(file_id, drive_client, label="PDF")
            except Exception as exc:
                self.log(
                    f"Gagal mengunduh dari link_dokumen ({link_dokumen}): {exc}. "
                    "Mencoba pencarian fallback di Google Drive..."
                )

        search_term = nomor_dokumen.split("/")[0].strip() if nomor_dokumen else ""
        if not search_term:
            self.log("Nomor dokumen dan link_dokumen kosong; unduh PDF dilewati.")
            return None

        year_match = re.search(r"\b(20\d{2})\b", nomor_dokumen)
        doc_year = year_match.group(1) if year_match else None
        escaped_term = search_term.replace("'", "\\'")
        query = (
            f"name contains '{escaped_term}' and mimeType = 'application/pdf'"
        )
        candidates = drive_client.list_files(page_size=50, query=query)
        pattern = re.compile(r"(^|[^\d])" + re.escape(search_term) + r"([^\d]|$)")

        matched = [c for c in candidates if pattern.search(c.get("name", ""))]
        if not matched:
            self.log(f"Tidak ditemukan PDF di Google Drive untuk nomor '{search_term}'.")
            return None

        if doc_year:
            year_matched = [c for c in matched if doc_year in c.get("name", "")]
            if year_matched:
                matched = year_matched

        chosen = matched[0]
        chosen_id = chosen["id"]
        dest = self.temp_dir / _sanitize_pdf_filename(
            chosen.get("name") or chosen_id, chosen_id
        )
        self.log(
            f"Mengunduh PDF hasil pencarian Drive ({chosen_id}): {dest.name}"
        )
        drive_client.download_file(chosen_id, dest)
        return dest

    def resolve_and_download_laporan_pdf(
        self, record: dict[str, Any], drive_client: DriveClient
    ) -> Path | None:
        """Download activity report PDF from T_kegiatan link or Drive Laporan folder."""
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        link_laporan = str(record.get("Link_Laporan_Kegiatan", "")).strip()
        if link_laporan:
            try:
                file_id = parse_file_id(link_laporan)
                return self._download_drive_file(
                    file_id, drive_client, label="PDF laporan kegiatan"
                )
            except Exception as exc:
                self.log(
                    f"Gagal mengunduh dari link_laporan_kegiatan ({link_laporan}): {exc}. "
                    "Mencoba pencarian di folder Drive Laporan Kegiatan..."
                )

        nomor_dokumen = str(record.get("Nomor_Dokumen", "")).strip()
        search_term = nomor_dokumen.split("/")[0].strip() if nomor_dokumen else ""
        if not search_term:
            self.log(
                "Laporan kegiatan tidak ditemukan di Google Drive; unggah laporan kegiatan dilewati."
            )
            return None

        year_match = re.search(r"\b(20\d{2})\b", nomor_dokumen)
        doc_year = (
            year_match.group(1)
            if year_match
            else str(record.get("Tanggal_Mulai_ISO", "")).strip()[:4]
        )

        root_folders = drive_client.list_files(
            folder_id=DRIVE_LAPORAN_KEGIATAN_FOLDER_ID,
            page_size=50,
            query="mimeType = 'application/vnd.google-apps.folder'",
        )
        lap_folder = next(
            (
                f
                for f in root_folders
                if f.get("name", "").strip().lower() == "lap_kegiatan"
            ),
            None,
        )
        base_folder_id = (
            lap_folder["id"] if lap_folder else DRIVE_LAPORAN_KEGIATAN_FOLDER_ID
        )
        subfolders = drive_client.list_files(
            folder_id=base_folder_id,
            page_size=50,
            query="mimeType = 'application/vnd.google-apps.folder'",
        )

        target_folder_ids: list[str] = []
        if doc_year:
            for sf in subfolders:
                if sf.get("name", "").strip() == doc_year:
                    target_folder_ids.append(sf["id"])
        for sf in subfolders:
            if sf["id"] not in target_folder_ids:
                target_folder_ids.append(sf["id"])
        target_folder_ids.append(base_folder_id)

        escaped_term = search_term.replace("'", "\\'")
        query = (
            f"name contains '{escaped_term}' and mimeType = 'application/pdf'"
        )
        pattern = re.compile(r"(^|[^\d])" + re.escape(search_term) + r"([^\d]|$)")

        matched: list[dict[str, Any]] = []
        for fid in target_folder_ids:
            candidates = drive_client.list_files(
                folder_id=fid, page_size=50, query=query
            )
            matched = [c for c in candidates if pattern.search(c.get("name", ""))]
            if matched:
                break

        if not matched:
            self.log(
                "Laporan kegiatan tidak ditemukan di Google Drive; unggah laporan kegiatan dilewati."
            )
            return None

        chosen = matched[0]
        chosen_id = chosen["id"]
        dest = self.temp_dir / _sanitize_pdf_filename(
            f"lap_{chosen.get('name') or chosen_id}", chosen_id
        )
        self.log(
            f"Mengunduh PDF laporan kegiatan dari Drive ({chosen_id}): {chosen.get('name', dest.name)}"
        )
        drive_client.download_file(chosen_id, dest)
        return dest

    def upload_laporan_kegiatan_after_save(
        self, record: dict[str, Any], drive_client: DriveClient
    ) -> bool:
        """Open Detail of row 1 on /kerma/kerma and upload activity report if found."""
        assert self.driver is not None
        try:
            self.log("Mengecek ketersediaan Laporan Kegiatan di Google Drive...")
            downloaded = self.resolve_and_download_laporan_pdf(record, drive_client)
            if not downloaded:
                return False

            processed = self.compress_pdf(downloaded)
            final_size = processed.stat().st_size
            if final_size > _MAX_PDF_BYTES:
                self.log(
                    f"Peringatan: Kompresi PDF laporan kegiatan masih melebihi 2 MB ({final_size / 1024 / 1024:.2f} MB); unggah dilewati."
                )
                return False

            wait = WebDriverWait(self.driver, 15)
            detail_btn = wait.until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, "table tbody tr:first-child button.btn-detail")
                )
            )
            before_handles = list(self.driver.window_handles)
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                detail_btn,
            )
            time.sleep(0.3)
            try:
                detail_btn.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", detail_btn)

            deadline = time.time() + 15
            switched = False
            while time.time() < deadline:
                handles = list(self.driver.window_handles)
                new_handles = [h for h in handles if h not in before_handles]
                if new_handles:
                    self.driver.switch_to.window(new_handles[-1])
                    switched = True
                    break
                if "/kerma/kerma/detail/" in (self.driver.current_url or ""):
                    switched = True
                    break
                time.sleep(0.3)

            if not switched:
                self.log(
                    "Peringatan: Halaman detail LaporKerma tidak terbuka setelah klik Detail."
                )
                return False

            wait.until(EC.presence_of_element_located((By.ID, "laporanPanel")))
            time.sleep(0.5)

            try:
                dropzone_pane = self.driver.find_element(
                    By.ID, "tabs-laporan-dropzone"
                )
                if "active" not in (dropzone_pane.get_attribute("class") or ""):
                    upload_tab = self.driver.find_element(
                        By.CSS_SELECTOR, "a[href='#tabs-laporan-dropzone']"
                    )
                    self.driver.execute_script("arguments[0].click();", upload_tab)
                    time.sleep(0.5)
            except Exception:
                pass

            if not self.upload_file(processed):
                return False

            time.sleep(2.0)
            save_btn = wait.until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, "#laporanPanel button.btn-save")
                )
            )
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                save_btn,
            )
            time.sleep(0.3)
            try:
                save_btn.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", save_btn)

            time.sleep(3.0)
            self.log(
                f"[LAPORAN_SAVED] Laporan kegiatan berhasil diunggah dan disimpan: {processed.name}"
            )
            return True
        except Exception as exc:
            self.log(
                f"Peringatan: Gagal mengunggah laporan kegiatan secara otomatis ({exc})."
            )
            return False

    def compress_pdf(self, input_path: Path) -> Path:
        """Compress PDF with PyMuPDF until under 1.95 MB when needed."""
        current_size = input_path.stat().st_size
        self.log(f"Ukuran file PDF: {current_size / 1024 / 1024:.2f} MB")
        if current_size <= _TARGET_PDF_BYTES:
            self.log("Ukuran file sudah di bawah batas 2 MB.")
            return input_path

        self.log(
            f"Mengompres PDF agar < {_TARGET_PDF_BYTES / 1024 / 1024:.2f} MB..."
        )
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        base_name = input_path.stem
        timestamp = int(time.time())
        best_path = input_path
        best_size = current_size

        attempt_qualities: list[int | None] = [None, 95, 85, 75, 65, 55, 45, 35, 25]
        for q in attempt_qualities:
            tag = str(q) if q is not None else "lossless"
            output_path = self.temp_dir / f"cmp_{base_name}_{tag}_{timestamp}.pdf"
            try:
                doc = fitz.open(str(input_path))
                try:
                    if q is None:
                        self.log("Percobaan kompresi lossless...")
                        doc.save(str(output_path), garbage=4, deflate=True)
                        zoom_label = "N/A"
                    else:
                        zoom = 2.0 if q >= 65 else (1.5 if q >= 45 else 1.0)
                        zoom_label = str(zoom)
                        self.log(
                            f"Percobaan kompresi rasterize (Q={q}%, Zoom={zoom_label})..."
                        )
                        matrix = fitz.Matrix(zoom, zoom)
                        pdf_compressed = fitz.open()
                        try:
                            for page in doc:
                                pix = page.get_pixmap(matrix=matrix)
                                new_page = pdf_compressed.new_page(
                                    width=page.rect.width, height=page.rect.height
                                )
                                new_page.insert_image(
                                    page.rect,
                                    stream=pix.tobytes("jpg", jpg_quality=q),
                                )
                            pdf_compressed.save(
                                str(output_path), garbage=4, deflate=True
                            )
                        finally:
                            pdf_compressed.close()
                finally:
                    doc.close()

                if output_path.exists():
                    new_size = output_path.stat().st_size
                    self.log(
                        f"Hasil (Q={q}, Zoom={zoom_label}): {new_size / 1024 / 1024:.2f} MB"
                    )
                    if new_size < best_size:
                        best_size = new_size
                        best_path = output_path
                    if new_size <= _TARGET_PDF_BYTES:
                        self.log(f"Kompresi berhasil: {output_path.name}")
                        return output_path
            except Exception as exc:
                self.log(f"Percobaan kompresi Q={q} gagal: {exc}")

        self.log(
            f"Menggunakan hasil kompresi terbaik: {best_path.name} "
            f"({best_size / 1024 / 1024:.2f} MB)"
        )
        return best_path

    def check_session(self) -> bool:
        """Check whether the Chrome profile holds an active LaporKerma session."""
        assert self.driver is not None
        try:
            self.log("Mengecek status sesi login LaporKerma...")
            self.driver.get(LAPORKERMA_FORM_URL)
            time.sleep(2)
            current_url = self.driver.current_url
            if "auth/login" not in current_url and "kemdiktisaintek.go.id" in current_url:
                self.log("Sesi login aktif terdeteksi di profil Chrome.")
                return True
            self.log(f"Sesi belum aktif (URL saat ini: {current_url}).")
            return False
        except Exception as exc:
            self.log(f"Pengecekan sesi mengalami kendala: {exc}")
            return False

    def open_browser_for_manual_login(self, wait_for_close: bool = True) -> None:
        """Open Chrome with the persistent bot profile at the LaporKerma login page."""
        self.setup_driver(detach=True)
        assert self.driver is not None
        self.log("Membuka halaman login LaporKerma...")
        self.driver.get(LAPORKERMA_LOGIN_URL)
        time.sleep(2)
        if (
            "auth/login" not in self.driver.current_url
            and "kemdiktisaintek.go.id" in self.driver.current_url
        ):
            self.log("Sudah dalam keadaan login! Sesi aktif tersimpan di profil Chrome.")
        else:
            self.log(
                "Browser Chrome terbuka. Silakan login secara manual (dan selesaikan reCAPTCHA). "
                "Setelah berhasil masuk dashboard, tutup jendela Chrome bot lalu lanjutkan perintah fill."
            )
        if wait_for_close:
            self.wait_until_closed()

    def wait_for_manual_login(
        self, timeout: int = 300, poll_interval: float = 1.5
    ) -> None:
        """Wait in the open Chrome window until manual login leaves the auth page."""
        assert self.driver is not None
        current_url = self.driver.current_url or ""
        if "auth/login" not in current_url:
            self.driver.get(LAPORKERMA_LOGIN_URL)
            time.sleep(1.5)

        self.log(
            "Sesi LaporKerma belum aktif. Silakan login secara manual (dan selesaikan reCAPTCHA) "
            "di jendela Chrome yang terbuka. Pengisian form akan berjalan otomatis setelah login berhasil."
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if not self.driver.window_handles:
                    raise RuntimeError("Jendela Chrome ditutup sebelum login selesai.")
                current_url = self.driver.current_url or ""
            except RuntimeError:
                raise
            except Exception:
                raise RuntimeError("Jendela Chrome ditutup sebelum login selesai.")

            if "/auth/" not in current_url and "kemdiktisaintek.go.id" in current_url:
                time.sleep(1.0)
                self.log("Login manual berhasil terdeteksi. Melanjutkan pengisian form...")
                return
            time.sleep(poll_interval)

        raise RuntimeError(f"Waktu tunggu login manual ({timeout} detik) habis.")

    def login(
        self, username: str = "", password: str = "", manual_timeout: int = 300
    ) -> None:
        """Ensure an active LaporKerma session via profile cookie, manual login, or credentials."""
        assert self.driver is not None
        if self.check_session():
            return

        if not username or not password:
            self.wait_for_manual_login(timeout=manual_timeout)
            return

        self.log("Sesi belum aktif. Mencoba login otomatis...")
        max_retries = 5
        for attempt in range(max_retries):
            if not self.driver:
                raise RuntimeError("Driver Chrome tidak aktif.")

            self.log(f"Percobaan login {attempt + 1}/{max_retries}...")
            try:
                self.driver.set_page_load_timeout(15)
                try:
                    self.driver.get(LAPORKERMA_LOGIN_URL)
                finally:
                    if self.driver:
                        self.driver.set_page_load_timeout(60)

                time.sleep(1)
                if (
                    "auth/login" not in self.driver.current_url
                    and "kemdiktisaintek.go.id" in self.driver.current_url
                ):
                    self.log("Sudah login.")
                    return

                wait = WebDriverWait(self.driver, 5)
                user_field = wait.until(
                    EC.presence_of_element_located((By.NAME, "username"))
                )
                pass_field = self.driver.find_element(By.NAME, "password")
                user_field.clear()
                user_field.send_keys(username)
                pass_field.clear()
                pass_field.send_keys(password)

                try:
                    submit_btn = self.driver.find_element(
                        By.CLASS_NAME, "login100-form-btn"
                    )
                except Exception:
                    submit_btn = self.driver.find_element(
                        By.XPATH, "//button[contains(text(), 'Login')]"
                    )
                submit_btn.click()

                time.sleep(5)
                if (
                    "auth/login" not in self.driver.current_url
                    and "kemdiktisaintek.go.id" in self.driver.current_url
                ):
                    self.log("Login berhasil.")
                    return

                page_src = self.driver.page_source.lower()
                if "detected as a spammer" in page_src:
                    raise RuntimeError(
                        "reCAPTCHA memblokir login otomatis ('detected as a spammer'). "
                        "Jalankan `laporkerma login` untuk login manual di Chrome."
                    )
            except Exception as exc:
                self.log(f"Percobaan {attempt + 1} gagal: {exc}")
                if "detected as a spammer" in str(exc).lower():
                    raise
                time.sleep(2)

        raise RuntimeError(
            "Login otomatis gagal. Jalankan `laporkerma login` untuk login manual di Chrome."
        )

    def _clear_and_type(
        self, element: Any, value: Any, *, dispatch_events: bool = False
    ) -> None:
        assert self.driver is not None
        try:
            element.send_keys(Keys.CONTROL + "a")
            element.send_keys(Keys.BACKSPACE)
        except Exception:
            pass
        element.clear()
        element.send_keys(str(value))
        if dispatch_events:
            self.driver.execute_script(
                "arguments[0].dispatchEvent(new Event('input', { bubbles: true }));",
                element,
            )
            self.driver.execute_script(
                "arguments[0].dispatchEvent(new Event('change', { bubbles: true }));",
                element,
            )

    def fill_select_standard(self, element: Any, value: str) -> bool:
        try:
            select = Select(element)
            try:
                select.select_by_visible_text(value)
            except Exception:
                select.select_by_value(value)
            return True
        except Exception:
            return False

    def fill_input_by_label_text(
        self,
        label_text: str,
        value: Any,
        *,
        is_select: bool = False,
        is_textarea: bool = False,
    ) -> None:
        if not value:
            return
        assert self.driver is not None
        self.log(f"Mengisi label '{label_text}' -> '{value}'")
        tag_name = "select" if is_select else "textarea" if is_textarea else "input"
        lbl_lit = to_xpath_literal(label_text)
        try:
            element = self.driver.find_element(
                By.XPATH, f"//label[contains(., {lbl_lit})]/following::{tag_name}[1]"
            )
        except Exception:
            element = self.driver.find_element(
                By.XPATH, f"//label[contains(., {lbl_lit})]/..//{tag_name}"
            )
        self.driver.execute_script("arguments[0].scrollIntoView(true);", element)
        time.sleep(0.3)
        if is_select:
            if not self.fill_select_standard(element, str(value)):
                self.fill_select2_interaction(element, str(value))
        else:
            self._clear_and_type(element, value)

    def fill_element_by_id(
        self, element_id: str, value: Any, *, is_select: bool = False
    ) -> None:
        if not value:
            return
        assert self.driver is not None
        self.log(f"Mengisi ID '{element_id}' -> '{value}'")
        wait = WebDriverWait(self.driver, 5)
        element = wait.until(EC.presence_of_element_located((By.ID, element_id)))
        self.driver.execute_script(
            "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
            element,
        )
        time.sleep(0.5)
        if is_select:
            if not self.fill_select_standard(element, str(value)):
                self.fill_select2_interaction(element, str(value))
        else:
            self._clear_and_type(element, value)

    def fill_element_by_name(
        self, element_name: str, value: Any, *, is_select: bool = False
    ) -> None:
        if not value:
            return
        assert self.driver is not None
        self.log(f"Mengisi Name '{element_name}' -> '{value}'")
        try:
            wait = WebDriverWait(self.driver, 5)
            try:
                element = wait.until(
                    EC.visibility_of_element_located((By.NAME, element_name))
                )
            except Exception:
                element = wait.until(
                    EC.presence_of_element_located((By.NAME, element_name))
                )
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                element,
            )
            time.sleep(0.5)
            if is_select:
                if not self.fill_select_standard(element, str(value)):
                    self.fill_select2_interaction(element, str(value))
            else:
                self._clear_and_type(element, value)
        except Exception as exc:
            self.log(f"Gagal mengisi Name '{element_name}': {exc}")

    def fill_element_by_partial_name(
        self, partial_name: str, value: Any, *, is_select: bool = False
    ) -> None:
        if not value:
            return
        assert self.driver is not None
        self.log(f"Mengisi Partial Name '*{partial_name}*' -> '{value}'")
        try:
            xpath = f"//*[contains(@name, '{partial_name}')]"
            WebDriverWait(self.driver, 5).until(
                EC.presence_of_element_located((By.XPATH, xpath))
            )
            elements = self.driver.find_elements(By.XPATH, xpath)
            element = next((el for el in elements if el.is_displayed()), None)
            if not element and elements:
                element = elements[-1]
            if not element:
                self.log(f"Elemen tidak ditemukan untuk *{partial_name}*")
                return
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                element,
            )
            time.sleep(0.3)
            if is_select:
                if not self.fill_select_standard(element, str(value)):
                    self.fill_select2_interaction(element, str(value))
            else:
                self._clear_and_type(element, value)
        except Exception as exc:
            self.log(f"Gagal mengisi Partial Name '{partial_name}': {exc}")

    def _close_select2(self, original_select: Any) -> None:
        """Close a Select2 dropdown cleanly without sending Escape inside modals."""
        assert self.driver is not None
        try:
            self.driver.execute_script(
                "if (window.jQuery) { $(arguments[0]).select2('close'); }",
                original_select,
            )
        except Exception:
            pass

    def fill_select2_interaction(
        self, original_select: Any, value: str, *, confirm: bool = True
    ) -> None:
        assert self.driver is not None
        try:
            is_multiple = original_select.get_attribute("multiple") is not None
            original_id = original_select.get_attribute("id")
            container = None
            if original_id:
                try:
                    inner = self.driver.find_element(
                        By.CSS_SELECTOR, f"#select2-{original_id}-container"
                    )
                    container = inner.find_element(
                        By.XPATH, "./ancestor::span[contains(@class, 'select2-selection')]"
                    )
                except Exception:
                    try:
                        container = self.driver.find_element(
                            By.XPATH,
                            f"//span[@role='combobox' and contains(@aria-labelledby, 'select2-{original_id}-container')]",
                        )
                    except Exception:
                        pass

            if not container:
                try:
                    sibling = original_select.find_element(
                        By.XPATH,
                        "following-sibling::span[contains(@class, 'select2-container')]",
                    )
                    container = sibling.find_element(
                        By.CSS_SELECTOR, ".select2-selection"
                    )
                except Exception:
                    self.log(f"Select2 container tidak ditemukan untuk '{value}'")
                    return

            if not is_multiple:
                self._close_select2(original_select)
                time.sleep(0.2)

            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                container,
            )
            time.sleep(0.5)
            try:
                container.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", container)

            time.sleep(1.0)
            search_box = None
            if is_multiple:
                try:
                    search_box = container.find_element(
                        By.CSS_SELECTOR, "input.select2-search__field"
                    )
                except Exception:
                    pass
            else:
                try:
                    search_box = WebDriverWait(self.driver, 3).until(
                        EC.visibility_of_element_located(
                            (
                                By.CSS_SELECTOR,
                                ".select2-container--open .select2-search--dropdown input.select2-search__field, .select2-container--open .select2-search--dropdown input",
                            )
                        )
                    )
                except Exception:
                    pass

            if search_box:
                search_box.clear()
                search_box.send_keys(value)
                time.sleep(1.2)
                if confirm:
                    search_box.send_keys(Keys.RETURN)
            else:
                wait = WebDriverWait(self.driver, 4)
                wait.until(
                    EC.presence_of_element_located(
                        (By.CSS_SELECTOR, "li.select2-results__option")
                    )
                )
                options = self.driver.find_elements(
                    By.CSS_SELECTOR, "li.select2-results__option"
                )
                val_lower = value.strip().lower()
                matched_opt = next(
                    (
                        opt
                        for opt in options
                        if val_lower in opt.text.strip().lower()
                        or opt.text.strip().lower() in val_lower
                    ),
                    None,
                )
                if matched_opt:
                    matched_opt.click()
                else:
                    val_lit = to_xpath_literal(val_lower)
                    option_xpath = (
                        "//li[contains(@class, 'select2-results__option') and "
                        f"contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), {val_lit})]"
                    )
                    wait.until(EC.element_to_be_clickable((By.XPATH, option_xpath))).click()

            if confirm:
                try:
                    self.driver.execute_script(
                        "$(arguments[0]).trigger('change');", original_select
                    )
                except Exception:
                    pass
        except Exception as exc:
            self.log(f"Interaksi Select2 gagal untuk '{value}': {exc}")

    def find_and_select_mitra(
        self, mitra_elem: Any, mitra_name: str, *, max_attempts: int = 5
    ) -> bool:
        """Try up to max_attempts name variants in Select2 to locate an existing mitra."""
        variants = _generate_mitra_search_variants(mitra_name, max_attempts=max_attempts)
        for idx, candidate in enumerate(variants, start=1):
            self.log(
                f"Mencari mitra (percobaan {idx}/{len(variants)}): '{candidate}'"
            )
            if self.fill_select2_pick_option(
                mitra_elem,
                candidate,
                option_validator=lambda txt: _is_mitra_option_match(mitra_name, txt),
            ):
                self.log(
                    f"Mitra '{mitra_name}' ditemukan menggunakan variasi '{candidate}'."
                )
                return True
        self.log(
            f"Mitra '{mitra_name}' tidak ditemukan setelah {len(variants)} alternatif: {variants}"
        )
        return False

    def fill_select2_pick_option(
        self,
        original_select: Any,
        keyword: str,
        *,
        pick_last: bool = False,
        option_validator: Callable[[str], bool] | None = None,
    ) -> bool:
        """Type keyword into Select2 and pick the first or last valid option."""
        assert self.driver is not None
        mode_str = "Last" if pick_last else "First"
        try:
            self.log(f"Mencari Select2 (Pick {mode_str}): '{keyword}'")
            self.fill_select2_interaction(original_select, keyword, confirm=False)

            try:
                WebDriverWait(self.driver, 8).until(
                    EC.presence_of_element_located(
                        (
                            By.CSS_SELECTOR,
                            ".select2-container--open li.select2-results__option, li.select2-results__option",
                        )
                    )
                )
            except Exception:
                self.log(f"Tidak ada hasil Select2 muncul untuk '{keyword}'.")
                self._close_select2(original_select)
                return False

            no_result_phrases = (
                "no results",
                "tidak ada",
                "tidak ditemukan",
                "data tidak ditemukan",
            )
            loading_phrases = (
                "searching",
                "mencari",
                "sedang mencari",
                "please enter",
                "silakan masukkan",
                "masukkan ",
                "ketik ",
                "loading",
                "memuat",
                "mengambil",
                "menampilkan",
            )

            valid_opts: list[Any] = []
            found_valid = False
            for _ in range(16):
                options = self.driver.find_elements(
                    By.CSS_SELECTOR, ".select2-container--open li.select2-results__option"
                )
                if not options:
                    options = self.driver.find_elements(
                        By.CSS_SELECTOR, "li.select2-results__option"
                    )

                valid_opts = []
                still_loading = False
                for opt in options:
                    try:
                        if not opt.is_displayed():
                            continue
                        txt = (opt.get_attribute("textContent") or "").strip()
                        lower_txt = txt.lower()
                        opt_class = (opt.get_attribute("class") or "").lower()
                        aria_live = (opt.get_attribute("aria-live") or "").lower()
                    except Exception:
                        continue

                    if any(p in lower_txt for p in no_result_phrases):
                        self.log(f"Select2 tidak menemukan data: '{txt}'")
                        self._close_select2(original_select)
                        return False
                    if (
                        "loading-results" in opt_class
                        or "select2-results__message" in opt_class
                        or aria_live == "assertive"
                        or any(p in lower_txt for p in loading_phrases)
                    ):
                        still_loading = True
                        continue
                    if txt:
                        valid_opts.append(opt)

                if valid_opts and not still_loading:
                    found_valid = True
                    break
                time.sleep(0.5)

            if not found_valid or not valid_opts:
                self.log(f"Tidak ada opsi valid ditemukan untuk '{keyword}'.")
                self._close_select2(original_select)
                return False

            candidate_opts = valid_opts
            if option_validator is not None:
                matched_opts: list[Any] = []
                rejected_texts: list[str] = []
                for opt in valid_opts:
                    opt_txt = (opt.get_attribute("textContent") or "").strip()
                    if option_validator(opt_txt):
                        matched_opts.append(opt)
                    else:
                        rejected_texts.append(opt_txt)
                if not matched_opts:
                    self.log(
                        f"Opsi Select2 untuk '{keyword}' ditolak karena tidak cocok dengan mitra target: {rejected_texts[:3]}"
                    )
                    self._close_select2(original_select)
                    return False
                candidate_opts = matched_opts

            target_opt = candidate_opts[-1] if pick_last else candidate_opts[0]
            target_text = (target_opt.get_attribute("textContent") or "").strip()
            self.log(f"Opsi dipilih: '{target_text}'")
            is_multiple = original_select.get_attribute("multiple") is not None

            def _is_selection_complete() -> bool:
                try:
                    open_drops = self.driver.find_elements(
                        By.CSS_SELECTOR, ".select2-container--open .select2-dropdown"
                    )
                    dropdown_open = any(d.is_displayed() for d in open_drops)
                    if not is_multiple:
                        val = original_select.get_attribute("value")
                        return bool(val and str(val).strip()) and not dropdown_open
                    return not dropdown_open
                except Exception:
                    return False

            try:
                target_opt.click()
            except Exception:
                pass
            time.sleep(0.4)

            if not _is_selection_complete():
                clickable_target = target_opt
                for sub_sel in (".border-bottom", "b"):
                    try:
                        clickable_target = target_opt.find_element(
                            By.CSS_SELECTOR, sub_sel
                        )
                        break
                    except Exception:
                        continue
                try:
                    self.driver.execute_script(
                        """
                        var el = arguments[0];
                        var li = arguments[1];
                        if (window.jQuery) {
                            try { $(li).trigger('mouseup'); } catch(e) {}
                            try { $(el).trigger('mouseup'); } catch(e) {}
                        }
                        li.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true, view: window}));
                        li.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, cancelable: true, view: window}));
                        el.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true, view: window}));
                        el.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, cancelable: true, view: window}));
                        el.click();
                        """,
                        clickable_target,
                        target_opt,
                    )
                except Exception:
                    pass
                time.sleep(0.4)

            if not _is_selection_complete() and (not pick_last or len(valid_opts) == 1):
                try:
                    search_boxes = self.driver.find_elements(
                        By.CSS_SELECTOR,
                        ".select2-container--open input.select2-search__field, input.select2-search__field",
                    )
                    for sb in search_boxes:
                        if sb.is_displayed():
                            sb.send_keys(Keys.RETURN)
                            break
                except Exception:
                    pass
                time.sleep(0.4)

            try:
                self.driver.execute_script(
                    "$(arguments[0]).trigger('change');", original_select
                )
            except Exception:
                pass

            time.sleep(1.0)
            if not is_multiple:
                final_val = original_select.get_attribute("value")
                if not final_val or not str(final_val).strip():
                    self.log(
                        f"Peringatan: nilai select masih kosong setelah memilih '{keyword}'."
                    )
                    return False
            return True
        except Exception as exc:
            self.log(f"Pick {mode_str} gagal untuk '{keyword}': {exc}")
            return False

    def fill_select2_search_click(
        self, original_select: Any, keyword: str, target_text: str
    ) -> None:
        assert self.driver is not None
        try:
            clean_keyword = _collapse_spaces(keyword)
            target_norm = _collapse_spaces(target_text).lower()
            self.fill_select2_interaction(original_select, clean_keyword, confirm=False)
            WebDriverWait(self.driver, 5).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, ".select2-container--open li.select2-results__option, li.select2-results__option")
                )
            )
            options = self.driver.find_elements(
                By.CSS_SELECTOR, ".select2-container--open li.select2-results__option"
            )
            if not options:
                options = self.driver.find_elements(
                    By.CSS_SELECTOR, "li.select2-results__option"
                )
            exact = next(
                (opt for opt in options if _collapse_spaces(opt.text).lower() == target_norm),
                None,
            )
            chosen = exact or next(
                (opt for opt in options if target_norm in _collapse_spaces(opt.text).lower()),
                None,
            )
            if chosen is not None:
                chosen_label = _collapse_spaces(chosen.text)
                chosen.click()
                self.log(f"Terpilih: {chosen_label}")
                return
            self._close_select2(original_select)
            self.log(f"Opsi '{target_text}' tidak ditemukan.")
        except Exception as exc:
            self.log(f"Search & Click gagal untuk '{target_text}': {exc}")

    def _dismiss_popup_ok(self, timeout: float = 6.0) -> bool:
        """Accept a browser alert or click OK on SweetAlert/modal confirmation."""
        assert self.driver is not None
        deadline = time.time() + timeout
        selectors = (
            (By.CSS_SELECTOR, "button.swal2-confirm"),
            (By.CSS_SELECTOR, ".sweet-alert button.confirm"),
            (By.CSS_SELECTOR, "button.confirm"),
            (
                By.XPATH,
                "//div[contains(@class,'swal') or contains(@class,'modal') or @role='dialog']"
                "//button[normalize-space()='OK' or normalize-space()='Ok' or normalize-space()='Tutup']",
            ),
        )
        while time.time() < deadline:
            try:
                alert = self.driver.switch_to.alert
                alert_text = alert.text
                alert.accept()
                self.log(f"Menutup alert browser: {alert_text}")
                time.sleep(0.5)
                return True
            except Exception:
                pass

            for by, locator in selectors:
                try:
                    for btn in self.driver.find_elements(by, locator):
                        if btn.is_displayed():
                            try:
                                btn.click()
                            except Exception:
                                self.driver.execute_script("arguments[0].click();", btn)
                            self.log(
                                "Menutup popup konfirmasi (OK) setelah simpan mitra."
                            )
                            time.sleep(0.8)
                            return True
                except Exception:
                    continue

            time.sleep(0.4)
        return False

    def add_new_mitra(self, mitra: dict[str, str]) -> None:
        """Open 'Add Mitra' modal and register a new partner in LaporKerma."""
        assert self.driver is not None
        mitra_name = mitra.get("nama", "")
        self.log(f"Membuka modal Tambah Mitra untuk '{mitra_name}'...")
        try:
            try:
                self.driver.find_element(By.TAG_NAME, "body").click()
                time.sleep(0.5)
            except Exception:
                pass

            add_btn = WebDriverWait(self.driver, 5).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "button.btn-mitra"))
            )
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                add_btn,
            )
            time.sleep(1.0)
            try:
                add_btn.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", add_btn)

            WebDriverWait(self.driver, 5).until(
                EC.visibility_of_element_located((By.ID, "mitraForm"))
            )
            time.sleep(1.0)

            klasifikasi = mitra.get("klasifikasi", "")
            if klasifikasi:
                try:
                    elem = self.driver.find_element(By.ID, "id_klas_mitra")
                    self.fill_select2_search_click(elem, klasifikasi, klasifikasi)
                except Exception as exc:
                    self.log(f"Gagal mengisi Klasifikasi Mitra: {exc}")

            self.fill_element_by_id("nm_mitra", mitra_name)
            self.fill_element_by_id("alamat_mitra", mitra.get("alamat", ""))

            negara = mitra.get("negara", "").title()
            if negara:
                try:
                    elem = self.driver.find_element(By.ID, "id_negara")
                    self.fill_select2_search_click(elem, negara, negara)
                except Exception as exc:
                    self.log(f"Gagal mengisi Negara Mitra: {exc}")

            self.fill_element_by_id("telp_mitra", mitra.get("telepon", ""))
            self.fill_element_by_id("web_mitra", mitra.get("website", ""))

            time.sleep(1.0)
            save_btn = self.driver.find_element(
                By.CSS_SELECTOR, "#mitraForm button.btn-save"
            )
            save_btn.click()
            self.log("Menyimpan Mitra baru...")
            time.sleep(1.0)
            self._dismiss_popup_ok(timeout=6.0)
            try:
                WebDriverWait(self.driver, 3).until(
                    EC.invisibility_of_element_located((By.ID, "mitraForm"))
                )
            except Exception:
                pass
            time.sleep(0.5)
        except Exception as exc:
            self.log(f"Alur Tambah Mitra gagal: {exc}")

    def upload_file(self, file_path: Path) -> bool:
        """Upload PDF file into LaporKerma dropzone."""
        assert self.driver is not None
        self.log(f"Mengunggah file PDF: {file_path.name}")
        try:
            try:
                upload_tabs = self.driver.find_elements(
                    By.XPATH,
                    "//a[contains(., 'Upload') or contains(@href, 'upload')] | "
                    "//button[contains(., 'Upload')] | //li[contains(., 'Upload')]//a",
                )
                for tab in upload_tabs:
                    if tab.is_displayed():
                        parent_cls = (
                            tab.find_element(By.XPATH, "..").get_attribute("class")
                            or ""
                        ).lower()
                        tab_cls = (tab.get_attribute("class") or "").lower()
                        if "active" not in parent_cls and "active" not in tab_cls:
                            self.driver.execute_script("arguments[0].click();", tab)
                            time.sleep(0.5)
                        break
            except Exception:
                pass

            try:
                remove_buttons = self.driver.find_elements(
                    By.XPATH,
                    "//a[contains(text(), 'Remove file')] | "
                    "//button[contains(text(), 'Remove file')] | //*[contains(@class, 'dz-remove')]",
                )
                for btn in remove_buttons:
                    if btn.is_displayed():
                        self.driver.execute_script("arguments[0].click();", btn)
                        time.sleep(0.3)
            except Exception:
                pass

            file_inputs = self.driver.find_elements(By.XPATH, "//input[@type='file']")
            file_input = next(
                (
                    inp
                    for inp in file_inputs
                    if "dz-hidden-input" in (inp.get_attribute("class") or "")
                ),
                file_inputs[0] if file_inputs else None,
            )
            if not file_input:
                self.log("Elemen input upload file tidak ditemukan.")
                return False

            file_input.send_keys(str(file_path.resolve()))
            self.log(f"File berhasil dimasukkan ke dropzone: {file_path.name}")
            time.sleep(2.0)
            return True
        except Exception as exc:
            self.log(f"Gagal mengunggah file: {exc}")
            return False

    def _find_first_displayed(self, xpaths: tuple[str, ...]) -> Any:
        assert self.driver is not None
        for xp in xpaths:
            try:
                for el in self.driver.find_elements(By.XPATH, xp):
                    if el.is_displayed():
                        return el
            except Exception:
                continue
        return None

    def fill_luaran(
        self, jumlah_val: str, satuan_val: str, luaran_val: str
    ) -> None:
        """Fill Luaran Volume, Satuan (@), and Keterangan fields."""
        if not (jumlah_val or satuan_val or luaran_val):
            self.log("Data T_output kosong untuk kegiatan ini. Melewati Luaran.")
            return

        assert self.driver is not None
        self.log(
            f"Mengisi Luaran -> Volume='{jumlah_val}', Satuan='{satuan_val}', Keterangan='{luaran_val}'"
        )

        elem_vol = self._find_first_displayed(
            (
                "//input[contains(@name, 'vol_luaran') or contains(@name, 'volume')]",
                "//*[contains(text(), 'Volume')]/following::input[1]",
                "//*[contains(@class, 'input-group')]//*[contains(text(), 'Volume')]/following-sibling::input",
            )
        )
        if elem_vol and jumlah_val:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                elem_vol,
            )
            time.sleep(0.3)
            self._clear_and_type(elem_vol, jumlah_val, dispatch_events=True)

        elem_satuan = self._find_first_displayed(
            (
                "//input[contains(@name, 'satuan_luaran') or contains(@name, 'satuan')]",
                "//*[normalize-space(text())='@']/following::input[1]",
                "//*[contains(@class, 'input-group')]//*[contains(text(), '@')]/following-sibling::input",
            )
        )
        if elem_satuan and satuan_val:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                elem_satuan,
            )
            time.sleep(0.3)
            self._clear_and_type(elem_satuan, satuan_val, dispatch_events=True)

        elem_out = self._find_first_displayed(
            (
                "//*[contains(@name, 'note_luaran') or contains(@name, 'ket_luaran')]",
                "//textarea[contains(@name, 'luaran')]",
                "//*[contains(text(), 'Ringkasan luaran')]/following::textarea[1]",
                "//*[normalize-space(text())='Luaran']/following::*[normalize-space(text())='Keterangan']/following::textarea[1]",
            )
        )
        if elem_out and luaran_val:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                elem_out,
            )
            time.sleep(0.3)
            self._clear_and_type(elem_out, luaran_val, dispatch_events=True)

    def _fill_kegiatan_section(self, record: dict[str, Any]) -> None:
        assert self.driver is not None
        jenis_raw = str(record.get("Jenis_Dokumen_Kerja_Sama", "")).upper()
        if "MOU" in jenis_raw:
            kegiatan_val = "Pengabdian Kepada Masyarakat"
        else:
            kegiatan_val = record.get("Kegiatan", "")
        if not kegiatan_val:
            return

        self.log(f"Mengisi Bentuk Kegiatan: {kegiatan_val}")
        success = False
        for target_id in ("select_kegiatan", "id_kegiatan"):
            try:
                elem_keg = self.driver.find_element(By.ID, target_id)
                if not self.fill_select_standard(elem_keg, kegiatan_val):
                    self.fill_select2_interaction(elem_keg, kegiatan_val)
                success = True
                break
            except Exception:
                continue

        if not success:
            try:
                self.fill_input_by_label_text(
                    "Bentuk Kegiatan", kegiatan_val, is_select=True
                )
                success = True
            except Exception as exc:
                self.log(f"Semua strategi pengisian Bentuk Kegiatan gagal: {exc}")

        if success:
            time.sleep(2.0)

        clean_nilai = _clean_int_str(record.get("Nilai_Kontrak", ""))
        if clean_nilai and clean_nilai != "0":
            self.fill_element_by_partial_name("[nilai_kontrak]", clean_nilai)

        sasaran_val = record.get("Sasaran", "")
        if sasaran_val:
            self.fill_element_by_partial_name("[id_program]", sasaran_val, is_select=True)
            try:
                self.driver.execute_script(
                    """
                    var el = document.querySelector('[name*="[id_program]"]');
                    if (el) {
                        if (window.jQuery) { $(el).trigger('change'); }
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                    """
                )
            except Exception:
                pass
            time.sleep(1.5)

        indikator_val = record.get("Indikator_Kinerja", "")
        if indikator_val:
            try:
                ind_elem = WebDriverWait(self.driver, 5).until(
                    EC.presence_of_element_located(
                        (By.XPATH, "//*[contains(@name, '[id_indikator]')]")
                    )
                )
                WebDriverWait(self.driver, 6).until(
                    lambda d: len(ind_elem.find_elements(By.TAG_NAME, "option")) > 1
                )
            except Exception:
                pass
            self.fill_element_by_partial_name(
                "[id_indikator]", indikator_val, is_select=True
            )

        self.fill_luaran(
            record.get("Luaran_Jumlah", ""),
            record.get("Luaran_Satuan", ""),
            record.get("Luaran", ""),
        )

    def wait_for_save(
        self, *, timeout: int = 900, poll_interval: float = 1.5
    ) -> str:
        """Poll Chrome for Save redirect ('saved'), red form alert ('error'), or 'timeout'."""
        assert self.driver is not None
        self.log(
            f"Menunggu Anda mengklik Simpan di Chrome (batas waktu {timeout // 60} menit)..."
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if not self.driver.window_handles:
                    self.log("Jendela Chrome ditutup sebelum penyimpanan terdeteksi.")
                    return "timeout"
                raw_url = self.driver.current_url or ""
            except Exception:
                self.log(
                    "Koneksi ke jendela Chrome terputus sebelum penyimpanan terdeteksi."
                )
                return "timeout"

            clean_url = raw_url.split("?", 1)[0].rstrip("/")
            if (
                "laporankerma.kemdiktisaintek.go.id" in clean_url
                and "/kerma/kerma/form" not in clean_url
                and "auth/login" not in clean_url
                and (
                    clean_url.endswith("/kerma/kerma")
                    or "/kerma/kerma/" in clean_url
                )
            ):
                self.log(f"[SAVED] Penyimpanan form terdeteksi (URL: {raw_url}).")
                return "saved"

            if "/kerma/kerma/form" in clean_url:
                try:
                    alerts = self.driver.find_elements(
                        By.CSS_SELECTOR, ".alert-danger, .alert-error"
                    )
                    messages: list[str] = []
                    for alert in alerts:
                        if not alert.is_displayed():
                            continue
                        text = (alert.text or "").replace("×", "").strip()
                        text = " ".join(text.split())
                        if text:
                            messages.append(text)
                    if messages:
                        self.log(
                            f"[SAVE_ERROR] Peringatan gagal simpan terdeteksi di LaporKerma: {' | '.join(messages)}"
                        )
                        return "error"
                except Exception:
                    pass

            time.sleep(poll_interval)

        self.log(
            f"Batas waktu tunggu Simpan ({timeout} detik) tercapai. "
            "Jalankan 'laporkerma mark-done <doc_id>' secara manual jika sudah disimpan."
        )
        return "timeout"

    def _wait_save_and_handle_result(
        self,
        record: dict[str, Any],
        client: DriveClient,
        *,
        allow_add_mitra: bool,
        username: str,
        password: str,
        save_timeout: int,
        retries_left: int,
        cached_pdf_path: Path | None = None,
    ) -> bool:
        """Wait for Save and upload activity report or retry form fill on red alert error."""
        status = self.wait_for_save(timeout=save_timeout)
        if status == "saved":
            self.upload_laporan_kegiatan_after_save(record, client)
            return True
        if status == "error" and retries_left > 0:
            self.log(
                f"Menjalankan ulang pengisian form secara otomatis setelah gagal simpan (sisa percobaan ulang: {retries_left})..."
            )
            return self.fill_record(
                record,
                allow_add_mitra=allow_add_mitra,
                drive_client=client,
                username=username,
                password=password,
                wait_for_save=True,
                save_timeout=save_timeout,
                _error_retries_left=retries_left - 1,
                cached_pdf_path=cached_pdf_path,
            )
        return False

    def fill_record(
        self,
        record: dict[str, Any],
        *,
        allow_add_mitra: bool = False,
        drive_client: DriveClient | None = None,
        username: str = "",
        password: str = "",
        wait_for_close: bool = True,
        wait_for_save: bool = True,
        save_timeout: int = 900,
        _error_retries_left: int = 2,
        cached_pdf_path: Path | None = None,
    ) -> bool:
        """Download PDF from Drive, open Chrome, and fill the LaporKerma form."""
        client = drive_client or DriveClient()
        final_upload_path: Path | None = None
        self.last_missing_mitras = []

        try:
            if cached_pdf_path and cached_pdf_path.exists():
                self.log(
                    f"Langkah 1/3: Menggunakan ulang PDF tersimpan: {cached_pdf_path.name}"
                )
                final_upload_path = cached_pdf_path
            else:
                self.log("Langkah 1/3: Menyiapkan PDF dari Google Drive...")
                downloaded = self.resolve_and_download_pdf(record, client)
                if downloaded:
                    processed = self.compress_pdf(downloaded)
                    final_size = processed.stat().st_size
                    if final_size > _MAX_PDF_BYTES:
                        self.log(
                            f"ERROR: Kompresi PDF masih melebihi 2 MB ({final_size / 1024 / 1024:.2f} MB)."
                        )
                        return False
                    final_upload_path = processed
                else:
                    self.log(
                        "Peringatan: PDF tidak ditemukan di Drive; upload dilewati."
                    )

            self.log("Langkah 2/3: Menyiapkan browser & sesi LaporKerma...")
            self.setup_driver(detach=True)
            self.login(username=username, password=password)

            assert self.driver is not None
            self.log("Langkah 3/3: Mengisi form LaporKerma...")
            self.driver.get(LAPORKERMA_FORM_URL)
            time.sleep(2.0)

            for href in (
                "#panel-penggiat-collapse-0",
                "#panel-penggiat-collapse-1",
                "#form-group-pic-0",
                "#form-group-pic-1",
            ):
                try:
                    link = self.driver.find_element(By.CSS_SELECTOR, f"a[href='{href}']")
                    if link.get_attribute("aria-expanded") == "false":
                        self.driver.execute_script(
                            "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                            link,
                        )
                        time.sleep(0.2)
                        link.click()
                        time.sleep(0.5)
                except Exception:
                    pass
            time.sleep(1.0)

            self.fill_element_by_id(
                "id_stat_kerma", record.get("Status", ""), is_select=True
            )
            self.fill_element_by_id("tgl_awal", record.get("Tanggal_Mulai", ""))
            self.fill_element_by_id("tgl_akhir", record.get("Tanggal_Berakhir", ""))

            if final_upload_path:
                self.upload_file(final_upload_path)

            jenis_raw = str(record.get("Jenis_Dokumen_Kerja_Sama", "")).upper()
            if "MOU" in jenis_raw:
                doc_type_val = "Memorandum of Understanding (MoU)"
            elif any(tok in jenis_raw for tok in ("PKS", "KONTRAK", "PSM")):
                doc_type_val = "Memorandum of Aggreement (MoA)"
            elif "RENCANA" in jenis_raw:
                doc_type_val = "Implementation Arrangement (IA)"
            else:
                doc_type_val = record.get("Jenis_Dokumen_Kerja_Sama", "")

            self.fill_element_by_id("id_jns_dok", doc_type_val, is_select=True)
            self.fill_element_by_id("no_dokumen", record.get("Nomor_Dokumen", ""))
            self.fill_element_by_id("judul_kerma", record.get("Judul_Kerja_Sama", ""))
            self.fill_element_by_id("note_kerma", record.get("Deskripsi", ""))

            mou_val = record.get("MOU", "")
            if mou_val:
                try:
                    parent_elem = self.driver.find_element(By.ID, "id_parent")
                    self.fill_select2_pick_option(parent_elem, mou_val)
                except Exception as exc:
                    self.log(f"Gagal mengisi Dasar Dokumen Kerjasama (MoU): {exc}")

            # Pihak 1: POLNEP
            base_p1 = "penggiat[0]"
            self.fill_element_by_name(f"{base_p1}[alamat]", DEFAULT_ALAMAT_POLNEP)

            selected_units: set[str] = set()
            unit_fallbacks: dict[str, str] = record.get("Unit_Pelaksana_Fallback", {})
            for unit in record.get("Unit_Pelaksana", []):
                try:
                    pick_last = "(J)" in unit
                    keyword = unit.replace("(J)", "").strip()
                    unit_select = self.driver.find_element(
                        By.NAME, "penggiat[0][pelaksana][]"
                    )
                    selected = self.fill_select2_pick_option(
                        unit_select, keyword, pick_last=pick_last
                    )
                    if selected:
                        selected_units.add(unit)
                    else:
                        fallback = unit_fallbacks.get(unit, "")
                        if fallback and fallback not in selected_units:
                            self.log(
                                f"Unit Pelaksana '{unit}' tidak ditemukan di Select2; "
                                f"fallback ke level jurusan '{fallback}'..."
                            )
                            fb_ok = self.fill_select2_pick_option(
                                unit_select,
                                fallback.replace("(J)", "").strip(),
                                pick_last=("(J)" in fallback),
                            )
                            if fb_ok:
                                selected_units.add(fallback)
                    time.sleep(0.5)
                except Exception as exc:
                    self.log(f"Gagal mengisi Unit Pelaksana '{unit}': {exc}")

            self.fill_element_by_name(
                f"{base_p1}[ttd_nama]", record.get("Nama_Penandatangan_Polnep", "")
            )
            self.fill_element_by_name(
                f"{base_p1}[ttd_jabatan]",
                record.get("Jabatan_Penandatangan_Polnep", ""),
            )
            self.fill_element_by_name(
                f"{base_p1}[pic_nama]", record.get("PIC_Polnep", "")
            )
            self.fill_element_by_name(
                f"{base_p1}[pic_jabatan]",
                record.get("Jabatan_PIC_Polnep", DEFAULT_JABATAN_PIC_POLNEP),
            )

            clean_anggaran = _clean_int_str(record.get("alokasi_anggaran", ""))
            if clean_anggaran:
                self.fill_element_by_name("penggiat[0][anggaran]", clean_anggaran)
            clean_income = _clean_int_str(record.get("income_generate", ""))
            if clean_income:
                self.fill_element_by_name("penggiat[0][income]", clean_income)

            # Pihak 2+: Mitra
            for idx, mitra in enumerate(record.get("Mitra_List", [])):
                mitra_name = mitra.get("nama", "").strip()
                if not mitra_name:
                    continue
                base_idx = idx + 1
                base_name = f"penggiat[{base_idx}]"

                if idx > 0:
                    try:
                        add_btn = self.driver.find_element(
                            By.CSS_SELECTOR,
                            "button.btn-add.btn-primary[title='Tambah Penggiat']",
                        )
                        self.driver.execute_script(
                            "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                            add_btn,
                        )
                        time.sleep(0.5)
                        add_btn.click()
                        time.sleep(1.0)
                    except Exception as exc:
                        self.log(f"Gagal menambah slot penggiat untuk '{mitra_name}': {exc}")
                        break

                mitra_found = False
                try:
                    mitra_elem = self.driver.find_element(
                        By.NAME, f"{base_name}[id_institusi]"
                    )
                    mitra_found = self.find_and_select_mitra(
                        mitra_elem, mitra_name, max_attempts=5
                    )
                except Exception as exc:
                    self.log(f"Pemilihan mitra '{mitra_name}' gagal: {exc}")

                time.sleep(1.0)
                if not mitra_found:
                    if allow_add_mitra:
                        self.add_new_mitra(mitra)
                        time.sleep(1.0)
                        try:
                            mitra_elem = self.driver.find_element(
                                By.NAME, f"{base_name}[id_institusi]"
                            )
                            self.fill_select2_pick_option(mitra_elem, mitra_name)
                            time.sleep(1.0)
                        except Exception as exc:
                            self.log(f"Pemilihan ulang mitra gagal: {exc}")
                    else:
                        self.last_missing_mitras.append(mitra_name)
                        self.log(
                            f"Mitra '{mitra_name}' tidak ditemukan dan tambah mitra baru dinonaktifkan."
                        )

                time.sleep(0.8)
                try:
                    pic_toggle = self.driver.find_element(
                        By.CSS_SELECTOR,
                        f"a.collapse-link-pic[href='#form-group-pic-{base_idx}']",
                    )
                    if pic_toggle.get_attribute("aria-expanded") != "true":
                        self.driver.execute_script(
                            "arguments[0].scrollIntoView({behavior: 'smooth', block: 'center'});",
                            pic_toggle,
                        )
                        time.sleep(0.3)
                        pic_toggle.click()
                        time.sleep(0.5)
                except Exception:
                    pass

                self.fill_element_by_name(
                    f"{base_name}[ttd_nama]", mitra.get("ttd_nama", "")
                )
                self.fill_element_by_name(
                    f"{base_name}[ttd_jabatan]", mitra.get("ttd_jabatan", "")
                )
                self.fill_element_by_name(
                    f"{base_name}[pic_nama]", mitra.get("pic_nama", "")
                )
                self.fill_element_by_name(
                    f"{base_name}[pic_jabatan]", mitra.get("pic_jabatan", "")
                )

            self._fill_kegiatan_section(record)

            self.log(
                f"Pengisian form selesai untuk '{record.get('Judul_Kerja_Sama', '')}'. "
                "Silakan periksa seluruh isian di jendela Chrome, lalu klik Simpan secara manual."
            )
            if self.last_missing_mitras:
                self.log(
                    f"[MITRA_NOT_FOUND] Mitra belum terdaftar di LaporKerma: {', '.join(self.last_missing_mitras)}"
                )
                self.log(
                    "Form tetap dibiarkan terbuka di Chrome. Konfirmasi di chat jika ingin langsung menambahkan mitra ini."
                )
                return False
            if wait_for_save:
                return self._wait_save_and_handle_result(
                    record,
                    client,
                    allow_add_mitra=allow_add_mitra,
                    username=username,
                    password=password,
                    save_timeout=save_timeout,
                    retries_left=_error_retries_left,
                    cached_pdf_path=final_upload_path,
                )
            if self._attached_to_existing:
                self.log(
                    "Jendela Chrome persisten dibiarkan tetap terbuka. "
                    "Setelah klik Simpan, Anda bisa langsung lanjut ke dokumen berikutnya tanpa login ulang."
                )
            elif wait_for_close:
                self.wait_until_closed()
            return True
        except Exception as exc:
            self.log(f"Gagal memproses dokumen {record.get('doc_id', '')}: {exc}")
            traceback.print_exc()
            return False

    def add_missing_mitras_on_current_form(
        self,
        record: dict[str, Any],
        *,
        drive_client: DriveClient | None = None,
        wait_for_save: bool = True,
        save_timeout: int = 900,
        _error_retries_left: int = 2,
    ) -> bool:
        """Add and select missing partners directly on the open Chrome form."""
        client = drive_client or DriveClient()
        try:
            self.setup_driver(detach=True)
            assert self.driver is not None
            if self.driver.window_handles:
                self.driver.switch_to.window(self.driver.window_handles[-1])

            for idx, mitra in enumerate(record.get("Mitra_List", [])):
                mitra_name = mitra.get("nama", "").strip()
                if not mitra_name:
                    continue
                base_name = f"penggiat[{idx + 1}]"
                mitra_elem = self.driver.find_element(
                    By.NAME, f"{base_name}[id_institusi]"
                )
                if (mitra_elem.get_attribute("value") or "").strip():
                    continue

                self.add_new_mitra(mitra)
                time.sleep(2.0)

                selected = False
                for attempt in range(2):
                    try:
                        mitra_elem = self.driver.find_element(
                            By.NAME, f"{base_name}[id_institusi]"
                        )
                        if self.fill_select2_pick_option(mitra_elem, mitra_name):
                            selected = True
                            break
                    except Exception as exc:
                        self.log(
                            f"Percobaan {attempt + 1} pilih ulang mitra '{mitra_name}' gagal: {exc}"
                        )
                    if attempt == 0:
                        time.sleep(1.5)

                if not selected:
                    self.log(
                        f"Peringatan: Mitra '{mitra_name}' sudah ditambahkan namun belum terpilih otomatis di Select2; silakan pilih manual di Chrome."
                    )

            if wait_for_save:
                return self._wait_save_and_handle_result(
                    record,
                    client,
                    allow_add_mitra=False,
                    username="",
                    password="",
                    save_timeout=save_timeout,
                    retries_left=_error_retries_left,
                )
            return True
        except Exception as exc:
            self.log(
                f"Gagal menambahkan mitra pada form terbuka untuk {record.get('doc_id', '')}: {exc}"
            )
            traceback.print_exc()
            return False
