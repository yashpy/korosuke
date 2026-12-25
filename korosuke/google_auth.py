"""Google OAuth for several accounts. One shared client secret, one token file per account.

Setup (once): Google Cloud console -> create OAuth client "Desktop app" -> download JSON to
~/.korosuke/google/credentials.json. Then per account: python -m korosuke --add-google-account personal
"""
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]


class GoogleAccounts:
    def __init__(self, root: Path):
        self.root = root
        self.credentials = root / "credentials.json"
        self.tokens = root / "tokens"

    def labels(self) -> list[str]:
        return sorted(p.stem for p in self.tokens.glob("*.json")) if self.tokens.is_dir() else []

    def creds(self, label: str):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        path = self.tokens / f"{label}.json"
        c = Credentials.from_authorized_user_file(str(path), SCOPES)
        if not c.valid and c.expired and c.refresh_token:
            c.refresh(Request())
            path.write_text(c.to_json())
        return c

    def add(self, label: str) -> str:
        """Interactive browser sign-in. Returns the token path."""
        from google_auth_oauthlib.flow import InstalledAppFlow

        if not self.credentials.exists():
            raise FileNotFoundError(
                f"Missing {self.credentials}. Create an OAuth 'Desktop app' client in Google Cloud and save its JSON there.")
        flow = InstalledAppFlow.from_client_secrets_file(str(self.credentials), SCOPES)
        c = flow.run_local_server(port=0, open_browser=True)
        self.tokens.mkdir(parents=True, exist_ok=True)
        path = self.tokens / f"{label}.json"
        path.write_text(c.to_json())
        path.chmod(0o600)
        return str(path)
