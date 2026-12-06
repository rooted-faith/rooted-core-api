"""
Validate configured Firebase service-account credentials locally without network calls.
"""

from typing import Optional

from firebase_admin import credentials


class FirebaseCredentialsProjectValidator:
    """Validate that configured Firebase credentials parse cleanly and expose their project_id."""

    def __init__(self, credentials_dict: Optional[dict]):
        self._credentials_dict = credentials_dict

    def get_project_id(self) -> Optional[str]:
        if not self._credentials_dict:
            return None
        credential = credentials.Certificate(self._credentials_dict)
        return credential.project_id
