"""Login programmatico (JWT Bearer) con cache su file e rinnovo automatico."""
import base64
import json
import os
import re
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
TOKEN_DIR = Path(__file__).resolve().parent.parent


def _exp(token):
    try:
        p = token.split(".")[1]
        p += "=" * (-len(p) % 4)
        return json.loads(base64.urlsafe_b64decode(p))["exp"]
    except Exception:
        return 0


class Auth:
    def __init__(self, username=None, password=None):
        self.username = (username or os.getenv("GAME_USERNAME", "")).strip()
        self.password = password if password is not None else os.getenv("GAME_PASSWORD", "")
        if not self.username or not self.password:
            raise RuntimeError(
                "Credenziali mancanti: imposta GAME_USERNAME e GAME_PASSWORD nel file .env "
                "(vedi .env.example) oppure usa -u / -p."
            )
        self._token = None
        self.player = None
        # Un token per account: con -u non si riusa mai quello di un altro giocatore
        safe_user = re.sub(r"[^A-Za-z0-9._-]", "_", self.username).strip(".") or "default"
        self.token_file = TOKEN_DIR / f".token-{safe_user}"
        if self.token_file.exists():
            self._token = self.token_file.read_text().strip()

    def invalidate(self):
        self._token = None

    def token(self, client):
        if self._token and _exp(self._token) - time.time() > 3600:
            return self._token
        # login diretto, senza passare da Client.request (evita ricorsione)
        r = client.s.post(client.base + "/api/auth/login",
                          json={"username": self.username, "password": self.password},
                          headers={"Content-Type": "application/json"}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"Login fallito: HTTP {r.status_code} {r.text[:200]}")
        data = r.json()
        self._token, self.player = data["token"], data.get("player")
        self.token_file.write_text(self._token)
        os.chmod(self.token_file, 0o600)
        return self._token
