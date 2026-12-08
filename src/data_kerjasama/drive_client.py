"""Google Drive v3 client wrapper."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from data_kerjasama.google_auth import get_credentials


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
