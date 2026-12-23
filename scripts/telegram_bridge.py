"""Jembatan Telegram Bot ke Antigravity CLI (`agy`) lokal."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
SESSION_FILE = REPO_ROOT / "data" / "telegram_sessions.json"
MAX_MESSAGE_LEN = 4000

TELEGRAM_STYLE_INSTRUCTION = (
    "[Instruksi Gaya Balasan Telegram]\n"
    "- Jawab ringkas, padat, dan nyaman dibaca di layar HP Telegram.\n"
    "- Gunakan emoticon sangat minimal (maksimal 1-2 saja hanya pada judul atau catatan penting; "
    "jangan pakai emoticon di tiap baris daftar).\n"
    "- Gunakan penomoran 1. 2. 3. untuk daftar data (usahakan 1 baris ringkas per item) "
    "dan hindari tabel Markdown.\n"
    "- Format tanggal wajib dd-MMM-YYYY (mis. 25-Des-2026).\n"
    "- Tutup dengan 1 kalimat ringkasan singkat bila relevan, lalu selalu akhiri dengan minimal "
    "3 saran lanjutan berformat persis:\n"
    "**Saran Pertanyaan Lanjutan:**\n"
    "1. ...\n"
    "2. ...\n"
    "3. ...\n"
    "- Jika pesan pengguna hanya berupa satu angka (mis. 1, 2, 3), anggap pengguna memilih nomor "
    "tersebut dari daftar **Saran Pertanyaan Lanjutan:** terakhir dan langsung eksekusi."
)


def build_telegram_prompt(user_text: str) -> str:
    """Gabungkan pesan pengguna dengan instruksi gaya balasan khusus Telegram."""
    return f"{TELEGRAM_STYLE_INSTRUCTION}\n\nPesan pengguna:\n{user_text}"


@dataclass(frozen=True)
class BridgeConfig:
    """Konfigurasi runtime jembatan Telegram ke Antigravity CLI."""

    bot_token: str
    allowed_user_ids: set[int]
    agy_bin: str
    agy_model: str | None
    agy_timeout: str


def load_config() -> BridgeConfig:
    """Muat dan validasi konfigurasi dari file `.env` dan environment."""
    load_dotenv(REPO_ROOT / ".env")

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN belum diisi di file .env. "
            "Tambahkan TELEGRAM_BOT_TOKEN=<token_bot> terlebih dahulu."
        )

    raw_users = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "").strip()
    if not raw_users:
        raise ValueError(
            "TELEGRAM_ALLOWED_USER_IDS belum diisi di file .env. "
            "Tambahkan ID user Telegram yang diizinkan (pisahkan dengan koma jika lebih dari satu)."
        )

    allowed_user_ids: set[int] = set()
    for part in raw_users.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            allowed_user_ids.add(int(cleaned))
        except ValueError as exc:
            raise ValueError(
                f"Nilai TELEGRAM_ALLOWED_USER_IDS tidak valid: '{cleaned}' (harus berupa angka)."
            ) from exc

    if not allowed_user_ids:
        raise ValueError("TELEGRAM_ALLOWED_USER_IDS tidak boleh kosong.")

    agy_bin = shutil.which("agy")
    if not agy_bin:
        fallback = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
        if fallback.is_file():
            agy_bin = str(fallback)
    if not agy_bin:
        raise FileNotFoundError(
            "Executable 'agy' tidak ditemukan di PATH maupun AppData\\Local\\agy\\bin\\agy.exe."
        )

    agy_model = os.getenv("AGY_MODEL", "").strip() or None
    agy_timeout = os.getenv("AGY_PRINT_TIMEOUT", "300s").strip() or "300s"

    return BridgeConfig(
        bot_token=bot_token,
        allowed_user_ids=allowed_user_ids,
        agy_bin=agy_bin,
        agy_model=agy_model,
        agy_timeout=agy_timeout,
    )


def load_sessions() -> dict[str, str]:
    """Muat pemetaan chat_id ke conversation_id dari file lokal."""
    if not SESSION_FILE.is_file():
        return {}
    try:
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if v}
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Gagal membaca {SESSION_FILE}: {exc}", file=sys.stderr)
    return {}


def save_sessions(sessions: dict[str, str]) -> None:
    """Simpan pemetaan chat_id ke conversation_id ke file lokal."""
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    SESSION_FILE.write_text(
        json.dumps(sessions, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def tg_call(
    token: str,
    method: str,
    payload: dict[str, Any],
    timeout: int = 35,
) -> dict[str, Any]:
    """Panggil endpoint Telegram Bot API dengan payload JSON."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def split_text(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    """Pecah teks panjang menjadi beberapa potongan agar aman untuk batas Telegram."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        slice_part = remaining[:limit]
        split_at = slice_part.rfind("\n")
        if split_at <= 0:
            split_at = slice_part.rfind(" ")
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def markdown_to_telegram_html(text: str) -> str:
    """Konversi Markdown dasar (**bold**, *italic*, `code`, heading) ke HTML aman Telegram."""
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", escaped, flags=re.MULTILINE)
    escaped = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<i>\1</i>", escaped)
    return escaped


def send_message(token: str, chat_id: int, text: str) -> None:
    """Kirim pesan ke Telegram dengan HTML formatting, fallback ke teks biasa bila ditolak."""
    clean_text = text.strip() or "(Respons kosong dari Antigravity)"
    for chunk in split_text(clean_text):
        html_chunk = markdown_to_telegram_html(chunk)
        try:
            tg_call(
                token,
                "sendMessage",
                {"chat_id": chat_id, "text": html_chunk, "parse_mode": "HTML"},
                timeout=20,
            )
        except urllib.error.HTTPError:
            tg_call(
                token,
                "sendMessage",
                {"chat_id": chat_id, "text": chunk},
                timeout=20,
            )


def send_typing(token: str, chat_id: int) -> None:
    """Kirim indikator 'typing' ke Telegram; abaikan error sementara."""
    try:
        tg_call(
            token,
            "sendChatAction",
            {"chat_id": chat_id, "action": "typing"},
            timeout=10,
        )
    except Exception:
        pass


def _parse_agy_json(stdout: str) -> dict[str, Any] | None:
    """Ambil objek JSON hasil keluaran `agy --output-format json`."""
    stripped = stdout.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    for line in reversed(stripped.splitlines()):
        candidate = line.strip()
        if not candidate.startswith("{"):
            continue
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and (
            "response" in parsed or "conversation_id" in parsed
        ):
            return parsed
    return None


def run_agy(
    cfg: BridgeConfig,
    prompt: str,
    conversation_id: str | None = None,
) -> tuple[str | None, str, str]:
    """Jalankan `agy -p` secara non-interaktif dan kembalikan (conversation_id, response, error)."""
    cmd = [
        cfg.agy_bin,
        "-p",
        build_telegram_prompt(prompt),
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "--print-timeout",
        cfg.agy_timeout,
    ]
    if conversation_id:
        cmd.extend(["--resume", conversation_id])
    if cfg.agy_model:
        cmd.extend(["--model", cfg.agy_model])

    result = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    payload = _parse_agy_json(result.stdout)
    if payload is not None:
        new_conv_id = payload.get("conversation_id") or conversation_id
        response_text = str(payload.get("response") or "").strip()
        status = str(payload.get("status") or "").upper()
        if result.returncode == 0 and (status == "SUCCESS" or response_text):
            return new_conv_id, response_text, ""
        err_msg = str(
            payload.get("error")
            or result.stderr
            or f"Status={status or 'UNKNOWN'}, exit={result.returncode}"
        ).strip()
        return new_conv_id, response_text, err_msg

    if result.returncode == 0 and result.stdout.strip():
        return conversation_id, result.stdout.strip(), ""

    err_detail = (
        result.stderr.strip()
        or result.stdout.strip()
        or f"Proses agy berhenti dengan kode {result.returncode}"
    )
    return conversation_id, "", err_detail


def _extract_command(text: str) -> str | None:
    """Ambil nama perintah slash tanpa suffix `@botname`, atau None bila bukan perintah."""
    if not text.startswith("/"):
        return None
    token = text.split(maxsplit=1)[0].lower()
    if "@" in token:
        token = token.split("@", 1)[0]
    return token


def _typing_loop(token: str, chat_id: int, stop_event: threading.Event) -> None:
    """Kirim aksi typing tiap 4 detik sampai agent selesai memproses."""
    while not stop_event.is_set():
        send_typing(token, chat_id)
        if stop_event.wait(4.0):
            break


def handle_message(
    cfg: BridgeConfig,
    sessions: dict[str, str],
    msg: dict[str, Any],
) -> None:
    """Tangani satu pesan masuk dari Telegram."""
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return

    user_id = (msg.get("from") or {}).get("id")
    if user_id not in cfg.allowed_user_ids:
        print(f"[IGNORED] Unauthorized user_id={user_id}")
        return

    text = (msg.get("text") or "").strip()
    if not text:
        send_message(cfg.bot_token, chat_id, "Saat ini bot hanya mendukung pesan teks.")
        return

    chat_key = str(chat_id)
    cmd = _extract_command(text)

    if cmd in {"/start", "/help"}:
        help_text = (
            "Asisten Antigravity Lokal (Polnep)\n\n"
            "Kirim pesan teks biasa untuk bertanya data kerja sama, cek/tambah task Google Tasks & jadwal Google Calendar, "
            "atau menjalankan perintah di workspace.\n\n"
            "Perintah tersedia:\n"
            "/new — Mulai percakapan (conversation) baru\n"
            "/status — Cek ID percakapan yang sedang aktif\n"
            "/help — Tampilkan bantuan ini"
        )
        send_message(cfg.bot_token, chat_id, help_text)
        return

    if cmd == "/new":
        sessions.pop(chat_key, None)
        save_sessions(sessions)
        send_message(
            cfg.bot_token,
            chat_id,
            "Percakapan baru dimulai. Pesan berikutnya akan membuka sesi Antigravity baru.",
        )
        return

    if cmd == "/status":
        active_id = sessions.get(chat_key)
        status_msg = (
            f"Percakapan aktif: {active_id}"
            if active_id
            else "Belum ada percakapan aktif. Kirim pesan apa saja untuk memulai sesi baru."
        )
        send_message(cfg.bot_token, chat_id, status_msg)
        return

    active_conv = sessions.get(chat_key)
    print(f"[MSG] user_id={user_id} conv={active_conv or 'NEW'} text={text[:80]!r}")

    stop_event = threading.Event()
    typing_thread = threading.Thread(
        target=_typing_loop,
        args=(cfg.bot_token, chat_id, stop_event),
        daemon=True,
    )
    typing_thread.start()

    try:
        new_conv_id, response_text, error_text = run_agy(
            cfg,
            prompt=text,
            conversation_id=active_conv,
        )
    finally:
        stop_event.set()
        typing_thread.join(timeout=1.0)

    if new_conv_id and new_conv_id != active_conv:
        sessions[chat_key] = new_conv_id
        save_sessions(sessions)

    if error_text and not response_text:
        reply = f"Gagal memproses permintaan:\n{error_text}"
    elif error_text:
        reply = f"{response_text}\n\n[Catatan error: {error_text}]"
    else:
        reply = response_text or "(Selesai tanpa output teks)"

    send_message(cfg.bot_token, chat_id, reply)


def main() -> int:
    """Jalankan long-polling Telegram Bot API untuk meneruskan pesan ke `agy`."""
    try:
        cfg = load_config()
    except (ValueError, FileNotFoundError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    try:
        me = tg_call(cfg.bot_token, "getMe", {}, timeout=15)
    except urllib.error.HTTPError as exc:
        print(f"[ERROR] Telegram API HTTP {exc.code}: {exc.reason}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[ERROR] Gagal terhubung ke Telegram API: {exc}", file=sys.stderr)
        return 1

    if not me.get("ok"):
        print(f"[ERROR] Telegram getMe gagal: {me}", file=sys.stderr)
        return 1

    bot_username = (me.get("result") or {}).get("username", "unknown")
    print(f"Bot aktif: @{bot_username}")
    print(f"User diizinkan: {len(cfg.allowed_user_ids)} user")
    print(f"Workspace: {REPO_ROOT}")
    print("Menunggu pesan Telegram... (tekan Ctrl+C untuk berhenti)")

    sessions = load_sessions()
    offset = 0

    try:
        while True:
            try:
                updates = tg_call(
                    cfg.bot_token,
                    "getUpdates",
                    {
                        "offset": offset,
                        "timeout": 30,
                        "allowed_updates": ["message"],
                    },
                    timeout=40,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                print(f"[WARN] Gangguan koneksi getUpdates: {exc}", file=sys.stderr)
                time.sleep(3)
                continue

            if not updates.get("ok"):
                print(f"[WARN] getUpdates mengembalikan ok=False: {updates}", file=sys.stderr)
                time.sleep(3)
                continue

            for item in updates.get("result", []):
                update_id = item.get("update_id")
                if isinstance(update_id, int):
                    offset = update_id + 1
                msg = item.get("message")
                if isinstance(msg, dict):
                    try:
                        handle_message(cfg, sessions, msg)
                    except Exception as exc:
                        print(f"[ERROR] Gagal menangani pesan: {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\nBot dihentikan.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
