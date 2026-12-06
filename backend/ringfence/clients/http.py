"""One HTTP base for every external API: timeouts, retries with backoff, rate limiting,
response validation, a safe on-disk cache and record/replay for offline demos.

Modes (per client):
  live   - call the API
  record - call the API and save the response under data/recordings/<service>/
  replay - never touch the network; serve saved recordings, fail clearly if one is missing
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2

ROOT = Path(__file__).resolve().parents[3]
RECORDINGS = ROOT / "data" / "recordings"
USER_AGENT = "RingFence-hackathon-demo/0.1 (open-source CATI planning demo)"


class ExternalAPIError(Exception):
    def __init__(self, service: str, message: str, retryable: bool = False):
        super().__init__(f"{service}: {message}")
        self.service, self.retryable = service, retryable


class ReplayMissing(ExternalAPIError):
    pass


class HttpClient:
    _locks: dict[str, threading.Lock] = {}
    _last_call: dict[str, float] = {}

    def __init__(self, service: str, *, mode: str = "live", timeout_s: float = 20.0, max_attempts: int = 3,
                 min_interval_s: float = 0.0, transport: httpx2.BaseTransport | None = None):  # fmt: skip
        if mode not in ("live", "record", "replay"):
            raise ValueError(f"bad mode {mode}")
        self.service, self.mode = service, mode
        self.max_attempts, self.min_interval_s = max_attempts, min_interval_s
        self._client = httpx2.Client(
            timeout=timeout_s, headers={"User-Agent": USER_AGENT}, transport=transport
        )
        self._locks.setdefault(service, threading.Lock())

    @staticmethod
    def key(method: str, url: str, payload: Any) -> str:
        return hashlib.sha256(
            json.dumps([method, url, payload], sort_keys=True, default=str).encode()
        ).hexdigest()[:24]

    def _rec_path(self, key: str) -> Path:
        return RECORDINGS / self.service / f"{key}.json"

    def request(self, method: str, url: str, *, params: dict | None = None, data: dict | None = None,
                json_body: Any = None, headers: dict | None = None, auth: tuple[str, str] | None = None,
                validate: Callable[[Any], None] | None = None, record_key_payload: Any = None) -> Any:  # fmt: skip
        """Returns parsed JSON. record_key_payload: what identifies the request (never include secrets)."""
        key = self.key(
            method, url, record_key_payload if record_key_payload is not None else [params, data, json_body]
        )
        if self.mode == "replay":
            p = self._rec_path(key)
            if not p.exists():
                raise ReplayMissing(self.service, f"no recording for request {key} (run once in record mode)")
            return json.loads(p.read_text(encoding="utf-8"))["response"]
        last_err: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            self._throttle()
            try:
                r = self._client.request(
                    method, url, params=params, data=data, json=json_body, headers=headers, auth=auth
                )
            except (httpx2.TimeoutException, httpx2.TransportError) as e:
                last_err = ExternalAPIError(
                    self.service, f"network error: {e.__class__.__name__}", retryable=True
                )
            else:
                if r.status_code == 429 or r.status_code >= 500:
                    last_err = ExternalAPIError(self.service, f"HTTP {r.status_code}", retryable=True)
                    retry_after = r.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        time.sleep(min(30, int(retry_after)))
                elif r.status_code >= 400:
                    raise ExternalAPIError(self.service, f"HTTP {r.status_code}: {r.text[:200]}")
                else:
                    try:
                        body = r.json()
                    except ValueError:
                        # some servers wrap backend failures in an HTTP 200 HTML page: treat as transient
                        last_err = ExternalAPIError(
                            self.service, f"non-JSON 200 response: {r.text[:120]!r}", retryable=True
                        )
                        if attempt < self.max_attempts:
                            time.sleep(min(8.0, 0.5 * 2 ** (attempt - 1)))
                        continue
                    if validate:
                        validate(body)
                    if self.mode == "record":
                        p = self._rec_path(key)
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_text(
                            json.dumps(
                                {
                                    "service": self.service,
                                    "url": url,
                                    "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                    "response": body,
                                }
                            )
                            + "\n",
                            encoding="utf-8",
                        )
                    return body
            if attempt < self.max_attempts:
                time.sleep(min(8.0, 0.5 * 2 ** (attempt - 1)) + random.uniform(0, 0.25))  # noqa: S311 (jitter)
        raise last_err or ExternalAPIError(self.service, "failed")

    def _throttle(self) -> None:
        if self.min_interval_s <= 0:
            return
        with self._locks[self.service]:
            wait = self._last_call.get(self.service, 0) + self.min_interval_s - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call[self.service] = time.monotonic()


def require(cond: bool, service: str, msg: str) -> None:
    if not cond:
        raise ExternalAPIError(service, f"invalid response: {msg}")
