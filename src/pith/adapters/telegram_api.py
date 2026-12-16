"""The Telegram Bot API over HTTPS: one request, one file download, nothing else.

Shared by the one-bot-per-user channel and by a host that serves many users from one bot. Errors
never carry the token: the URL does, so every error is raised `from None` and redacted."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

DEFAULT_API = "https://api.telegram.org"


class Refused(RuntimeError):
    """Telegram refused one request for good (bad file id, file too big): skip, do not retry."""


class Api:
    """Calls for one bot token against one API base."""

    def __init__(self, token: str, base: str = DEFAULT_API, timeout: float = 35):
        self.token, self.base, self.timeout = token, base.rstrip("/"), timeout

    def clean(self, text) -> str:
        """`text` with the token removed, cut to a short line."""
        return str(text).replace(self.token, "***")[:200]

    def post(self, method: str, payload: dict):
        """The `result` of a Bot API call; Refused for a 400/404 or `ok: false`, RuntimeError else."""
        req = urllib.request.Request(
            f"{self.base}/bot{self.token}/{method}", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            cls = Refused if e.code in (400, 404) else RuntimeError
            raise cls(f"telegram {method}: HTTP {e.code}") from None
        except (OSError, ValueError) as e:  # URLError is an OSError
            raise RuntimeError(f"telegram {method}: {type(e).__name__}") from None
        if not isinstance(data, dict) or not data.get("ok"):
            raise Refused(f"telegram {method}: {self.clean((data or {}).get('description', 'error'))}")
        return data["result"]

    def download(self, file_id: str, limit: int) -> bytes | None:
        """The file's bytes, or None when it is larger than `limit`."""
        path = self.post("getFile", {"file_id": file_id}).get("file_path")
        if not path:
            return None
        try:
            with urllib.request.urlopen(f"{self.base}/file/bot{self.token}/{path}",
                                        timeout=60) as r:
                data = r.read(limit + 1)
        except urllib.error.HTTPError as e:
            # a 4xx will not get better on retry: skip the file, do not wedge the channel
            cls = Refused if 400 <= e.code < 500 and e.code not in (401, 429) else RuntimeError
            raise cls(f"telegram download: HTTP {e.code}") from None
        except OSError as e:
            raise RuntimeError(f"telegram download: {type(e).__name__}") from None
        return None if len(data) > limit else data
