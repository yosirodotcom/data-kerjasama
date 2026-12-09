"""Firebase Admin / Cloud Firestore client helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import firebase_admin
from firebase_admin import credentials, firestore

from data_kerjasama.config import FIREBASE_CREDENTIALS_FILE


def get_firestore_client(credentials_file: Path | None = None) -> Any:
    """Initialize firebase_admin once and return a Firestore client."""
    cred_path = credentials_file or FIREBASE_CREDENTIALS_FILE
    if not cred_path.exists():
        raise FileNotFoundError(
            f"Firebase service account key not found at {cred_path}"
        )

    if not firebase_admin._apps:
        cred = credentials.Certificate(str(cred_path))
        firebase_admin.initialize_app(cred)

    return firestore.client()


def batch_sync_collection(
    db: Any,
    collection_name: str,
    upserts: dict[str, dict[str, Any]],
    deletes: list[str],
    batch_size: int = 400,
) -> None:
    """Write upserts and deletes to a Firestore collection in bounded batches."""
    col_ref = db.collection(collection_name)
    operations: list[tuple[str, str, dict[str, Any] | None]] = [
        ("set", doc_id, data) for doc_id, data in upserts.items()
    ]
    operations.extend(("delete", doc_id, None) for doc_id in deletes)

    for start in range(0, len(operations), batch_size):
        batch = db.batch()
        for op, doc_id, data in operations[start : start + batch_size]:
            doc_ref = col_ref.document(doc_id)
            if op == "set":
                batch.set(doc_ref, data)
            else:
                batch.delete(doc_ref)
        batch.commit()
