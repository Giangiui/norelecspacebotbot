"""Wrapper HTTP: header, Bearer token, retry, jitter."""
import logging
import random
import time

from curl_cffi import requests

log = logging.getLogger("bot.client")


class ApiError(Exception):
    def __init__(self, status, body):
        self.status, self.body = status, body
        super().__init__(f"HTTP {status}: {body}")

    @property
    def message(self):
        if isinstance(self.body, dict):
            return str(self.body.get("detail") or self.body.get("message") or self.body)
        return str(self.body)


class Client:
    def __init__(self, base_url, auth, jitter=(0.04, 0.10), retries=4):
        self.base = base_url.rstrip("/")
        self.auth = auth
        self.jitter = jitter
        self.retries = retries
        self.s = requests.Session(impersonate="chrome")

    def _headers(self):
        return {"Authorization": f"Bearer {self.auth.token(self)}",
                "Content-Type": "application/json", "Accept": "application/json"}

    def request(self, method, path, json=None, params=None):
        time.sleep(random.uniform(*self.jitter))
        relogged = False
        for attempt in range(1, self.retries + 1):
            try:
                r = self.s.request(method, self.base + path, json=json, params=params,
                                   headers=self._headers(), timeout=15)
            except Exception as e:  # rete / TLS
                log.warning("%s %s errore rete (%s) tentativo %d", method, path, e, attempt)
                time.sleep(min(2 ** attempt, 30))
                continue
            if r.status_code == 401 and not relogged:
                log.info("401: rinnovo token")
                self.auth.invalidate()
                relogged = True
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                wait = float(r.headers.get("retry-after", 2 ** attempt))
                log.warning("%s %s -> %d, retry tra %.0fs", method, path, r.status_code, wait)
                time.sleep(min(wait, 60))
                continue
            try:
                body = r.json()
            except Exception:
                body = r.text
            if r.status_code >= 400:
                raise ApiError(r.status_code, body)
            return body
        raise ApiError(0, f"{method} {path}: tentativi esauriti")

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, json=None):
        return self.request("POST", path, json=json)

    def put(self, path, json=None):
        return self.request("PUT", path, json=json)
