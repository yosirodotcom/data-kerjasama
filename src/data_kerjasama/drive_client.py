"""Google Drive v3 client wrapper."""

from __future__ import annotations

import io
import mimetypes
import re
from pathlib import Path
from typing import Any, Sequence

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

from data_kerjasama.google_auth import get_credentials

_DRIVE_URL_PATTERNS = (
    re.compile(r"/d/([a-zA-Z0-9_-]+)"),
    re.compile(r"/folders/([a-zA-Z0-9_-]+)"),
    re.compile(r"[?&]id=([a-zA-Z0-9_-]+)"),
)


def parse_file_id(id_or_url: str) -> str:
    """Extract a Google Drive/Docs/Folders ID from a URL or return a plain ID."""
    text = id_or_url.strip()
    if not text:
        raise ValueError("Empty Drive file ID or URL.")
    if "http" not in text and "/" not in text:
        return text
    for pattern in _DRIVE_URL_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    raise ValueError(f"Could not extract Drive file ID from: {id_or_url}")


class DriveClient:
    """Thin client for listing, reading, downloading, and linking Drive files."""

    def __init__(self, creds: Credentials | None = None) -> None:
        self._creds = creds or get_credentials()
        self._service = build("drive", "v3", credentials=self._creds)

    def list_files(
        self,
        folder_id: str | None = None,
        page_size: int = 20,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        """List non-trashed Drive files, optionally filtered by folder or query."""
        clauses = ["trashed = false"]
        if folder_id:
            clauses.append(f"'{folder_id}' in parents")
        if query:
            clauses.append(f"({query})")

        response = (
            self._service.files()
            .list(
                q=" and ".join(clauses),
                pageSize=page_size,
                fields="files(id, name, mimeType, webViewLink, modifiedTime)",
                orderBy="modifiedTime desc",
            )
            .execute()
        )
        return response.get("files", [])

    def search_fulltext(
        self,
        terms: Sequence[str],
        folder_ids: Sequence[str] | None = None,
        mime_types: Sequence[str] | None = None,
        page_size: int = 20,
    ) -> list[dict[str, Any]]:
        """Search Drive files by fullText content match across one or more terms."""
        cleaned_terms: list[str] = []
        seen_terms: set[str] = set()
        for term in terms:
            t = term.strip()
            if t and t.lower() not in seen_terms:
                seen_terms.add(t.lower())
                cleaned_terms.append(t)
        if not cleaned_terms:
            return []

        base_clauses = ["trashed = false"]
        if folder_ids:
            parent_expr = " or ".join(f"'{fid}' in parents" for fid in folder_ids)
            base_clauses.append(f"({parent_expr})")
        if mime_types:
            mime_expr = " or ".join(f"mimeType = '{m}'" for m in mime_types)
            base_clauses.append(f"({mime_expr})")

        by_id: dict[str, dict[str, Any]] = {}
        for term in cleaned_terms:
            escaped = term.replace("\\", "\\\\").replace("'", "\\'")
            query = " and ".join([*base_clauses, f"fullText contains '{escaped}'"])
            response = (
                self._service.files()
                .list(
                    q=query,
                    pageSize=page_size,
                    fields="files(id, name, mimeType, webViewLink, modifiedTime, parents)",
                    orderBy="modifiedTime desc",
                )
                .execute()
            )
            for item in response.get("files", []):
                fid = item.get("id")
                if not fid:
                    continue
                entry = by_id.setdefault(fid, {**item, "matched_terms": []})
                if term not in entry["matched_terms"]:
                    entry["matched_terms"].append(term)

        results = sorted(
            by_id.values(),
            key=lambda item: item.get("modifiedTime") or "",
            reverse=True,
        )
        results.sort(key=lambda item: len(item["matched_terms"]), reverse=True)
        return results

    def list_folder_file_ids(self, folder_id: str) -> dict[str, str]:
        """Return a mapping of filename -> file_id for all non-trashed files in folder_id."""
        file_ids: dict[str, str] = {}
        page_token: str | None = None
        query = f"'{folder_id}' in parents and trashed = false"

        while True:
            response = (
                self._service.files()
                .list(
                    q=query,
                    pageSize=1000,
                    fields="nextPageToken, files(id, name)",
                    pageToken=page_token,
                )
                .execute()
            )
            for item in response.get("files", []):
                name = item.get("name")
                file_id = item.get("id")
                if name and file_id:
                    file_ids[name] = file_id
            page_token = response.get("nextPageToken")
            if not page_token:
                break

        return file_ids

    def list_folder_media(
        self,
        folder_id: str,
        max_depth: int = 2,
    ) -> list[dict[str, str]]:
        """Recursively list image and video files in a Drive folder up to max_depth."""
        media: list[dict[str, str]] = []
        visited: set[str] = set()

        def _walk(current_folder_id: str, depth: int, folder_label: str) -> None:
            if current_folder_id in visited:
                return
            visited.add(current_folder_id)

            page_token: str | None = None
            query = f"'{current_folder_id}' in parents and trashed = false"
            while True:
                response = (
                    self._service.files()
                    .list(
                        q=query,
                        pageSize=1000,
                        fields="nextPageToken, files(id, name, mimeType)",
                        pageToken=page_token,
                    )
                    .execute()
                )
                for item in response.get("files", []):
                    file_id = item.get("id")
                    name = item.get("name") or ""
                    mime = item.get("mimeType") or ""
                    if not file_id:
                        continue
                    if mime.startswith("image/") or mime.startswith("video/"):
                        media.append(
                            {
                                "file_id": file_id,
                                "name": name,
                                "type": "image" if mime.startswith("image/") else "video",
                                "mime_type": mime,
                                "folder": folder_label,
                            }
                        )
                    elif (
                        mime == "application/vnd.google-apps.folder"
                        and depth < max_depth
                    ):
                        child_label = (
                            name if not folder_label else f"{folder_label}/{name}"
                        )
                        _walk(file_id, depth + 1, child_label)
                page_token = response.get("nextPageToken")
                if not page_token:
                    break

        _walk(folder_id, 0, "")
        media.sort(
            key=lambda item: (
                item["folder"].lower(),
                item["name"].lower(),
                item["file_id"],
            )
        )
        return media

    def get_file_metadata(self, file_id: str) -> dict[str, Any]:
        """Fetch metadata for a single Drive file by ID."""
        return (
            self._service.files()
            .get(
                fileId=file_id,
                fields="id, name, mimeType, webViewLink, modifiedTime, parents",
            )
            .execute()
        )

    def download_file(self, file_id: str, dest_path: Path) -> Path:
        """Download a binary file (e.g., PDF) to dest_path."""
        request = self._service.files().get_media(fileId=file_id)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with dest_path.open("wb") as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()
        return dest_path

    def export_google_doc(self, file_id: str, mime_type: str = "text/plain") -> bytes:
        """Export a native Google Workspace file (e.g., Google Doc) to bytes."""
        request = self._service.files().export_media(fileId=file_id, mimeType=mime_type)
        buffer = io.BytesIO()
        downloader = MediaIoBaseDownload(buffer, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return buffer.getvalue()

    def get_share_link(self, file_id: str) -> str:
        """Return the webViewLink for a Drive file."""
        meta = self.get_file_metadata(file_id)
        return meta.get("webViewLink", "")

    def upload_file(
        self,
        local_path: Path,
        folder_id: str,
        name: str | None = None,
        mime_type: str | None = None,
    ) -> dict[str, Any]:
        """Upload a local file to a Google Drive folder and return its metadata."""
        if not local_path.is_file():
            raise FileNotFoundError(f"Local file not found: {local_path}")
        resolved_mime = (
            mime_type
            or mimetypes.guess_type(str(local_path))[0]
            or "application/octet-stream"
        )
        metadata = {
            "name": name or local_path.name,
            "parents": [folder_id],
        }
        media = MediaFileUpload(str(local_path), mimetype=resolved_mime, resumable=True)
        return (
            self._service.files()
            .create(
                body=metadata,
                media_body=media,
                fields="id, name, mimeType, webViewLink",
            )
            .execute()
        )
