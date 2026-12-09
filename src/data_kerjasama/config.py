"""Central configuration and Google OAuth scopes."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SECRETS_DIR = PROJECT_ROOT / "secrets"
DATA_DIR = Path(os.getenv("DATA_DIR", PROJECT_ROOT / "data"))
STAGING_DIR = Path(os.getenv("STAGING_DIR", PROJECT_ROOT / "staging"))
SHEETS_FOLDER_ID = os.getenv("GOOGLE_SHEETS_FOLDER_ID", "")
DRIVE_DOCS_2026_SCANS_FOLDER_ID = os.getenv(
    "DRIVE_DOCS_2026_SCANS_FOLDER_ID", "15Y7NYl8hrwDN9dBfbdjgzlM3p-JEP4q2"
)
DRIVE_SPKSE_FOLDER_ID = os.getenv(
    "DRIVE_SPKSE_FOLDER_ID", "1GtFWliU7r3d-8WNDVISBP_-k5q8Tn8ed"
)
DRIVE_SPKSE_2026_FOLDER_ID = os.getenv(
    "DRIVE_SPKSE_2026_FOLDER_ID", "1Cf5Ns10T7Oj8MbxfRwJipuu6wEvzCSyb"
)

CREDENTIALS_FILE = Path(
    os.getenv("GOOGLE_CREDENTIALS_FILE", SECRETS_DIR / "credentials.json")
)
TOKEN_FILE = Path(
    os.getenv("GOOGLE_TOKEN_FILE", SECRETS_DIR / "token.json")
)
FIREBASE_CREDENTIALS_FILE = Path(
    os.getenv(
        "FIREBASE_CREDENTIALS_FILE",
        SECRETS_DIR / "firebase-service-account.json",
    )
)

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/forms.body",
    "https://www.googleapis.com/auth/forms.responses.readonly",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/calendar",
]
