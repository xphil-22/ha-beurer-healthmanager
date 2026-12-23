"""Async client for the beurer HealthManager Pro cloud (unofficial, observed from app 1.22.1)."""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import aiohttp

SSO_URL = "https://sso.connect.beurer.com"
API_URLS = {
    "eu": "https://hmpro.connect.beurer.com",
    "us": "https://hmpro-us.connect.beurer.com",
}
# Public OAuth client of the official app (the same for every user, not a personal secret).
CLIENT_ID = "beurersso"
CLIENT_SECRET = "xm(n%TJe:~6s#5Sw"
SCOPE = "offline_access hmanager hmanagerus sso"
PAGE_SIZE = 100

# Plausible range for "id is a unix timestamp" (2000-01-01 .. 2100-01-01).
_TS_MIN, _TS_MAX = 946_684_800, 4_102_444_800


class BeurerAuthError(Exception):
    """Credentials rejected."""


class BeurerApiError(Exception):
    """Any other API failure."""


def record_time(record: dict[str, Any]) -> datetime | None:
    """Measurement time of a record. For all observed categories `id` is the unix timestamp (s)."""
    for key in ("id", "itemUpdate"):
        try:
            ts = int(record.get(key))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if _TS_MIN < ts < _TS_MAX:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
    return None


def _sort_key(record: dict[str, Any]) -> float:
    ts = record_time(record)
    return ts.timestamp() if ts else 0.0


def _jwt_claims(token: str) -> dict[str, Any]:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {}


class BeurerHealthManagerApi:
    def __init__(self, session: aiohttp.ClientSession, email: str, password: str, region: str = "eu") -> None:
        self._session = session
        self._email = email
        self._password = password
        self._base = API_URLS[region]
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at = 0.0
        self.claims: dict[str, Any] = {}

    @property
    def account_id(self) -> str | None:
        """Stable account id (`sub` claim); survives e-mail changes."""
        return self.claims.get("sub")

    @property
    def first_name(self) -> str | None:
        return self.claims.get("firstname") or None

    async def _token_request(self, form: dict[str, Any]) -> None:
        form = {**form, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "scope": SCOPE, "version": "2"}
        try:
            async with self._session.post(
                f"{SSO_URL}/connect/token", data=form, timeout=aiohttp.ClientTimeout(total=30)
            ) as r:
                if r.status in (400, 401):
                    raise BeurerAuthError(await r.text())
                if r.status != 200:
                    raise BeurerApiError(f"token endpoint HTTP {r.status}: {await r.text()}")
                tok = await r.json(content_type=None)
        except aiohttp.ClientError as err:
            raise BeurerApiError(str(err)) from err
        except TimeoutError as err:
            raise BeurerApiError("token endpoint timeout") from err
        self._access_token = tok["access_token"]
        self._refresh_token = tok.get("refresh_token") or self._refresh_token
        self._expires_at = time.monotonic() + int(tok.get("expires_in", 3600)) - 60
        self.claims = _jwt_claims(self._access_token) or self.claims

    async def login(self) -> None:
        await self._token_request({"grant_type": "password", "username": self._email, "password": self._password})

    async def _ensure_token(self) -> None:
        if self._access_token and time.monotonic() < self._expires_at:
            return
        if self._refresh_token:
            try:
                await self._token_request({"grant_type": "refresh_token", "refresh_token": self._refresh_token})
                return
            except (BeurerAuthError, BeurerApiError):
                self._refresh_token = None
        await self.login()

    async def _sync(self, end_time: int | None = None) -> dict[str, Any]:
        await self._ensure_token()
        params: dict[str, Any] = {"takeCount": PAGE_SIZE}
        if end_time is not None:
            params["endTime"] = end_time
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {self._access_token}"}
            try:
                async with self._session.post(
                    f"{self._base}/api/v1.1/sync", params=params, json={}, headers=headers,
                    timeout=aiohttp.ClientTimeout(total=60),
                ) as r:
                    if r.status == 401 and attempt == 0:
                        self._access_token = None
                        await self._ensure_token()
                        continue
                    if r.status != 200:
                        raise BeurerApiError(f"sync HTTP {r.status}: {await r.text()}")
                    return await r.json(content_type=None) or {}
            except aiohttp.ClientError as err:
                raise BeurerApiError(str(err)) from err
            except TimeoutError as err:
                raise BeurerApiError("sync timeout") from err
        raise BeurerAuthError("unauthorized after token refresh")

    async def get_profile(self) -> dict[str, Any]:
        """User profile/settings of the app (unit formats etc.)."""
        await self._ensure_token()
        headers = {"Authorization": f"Bearer {self._access_token}"}
        try:
            async with self._session.get(
                f"{self._base}/api/v1/user", headers=headers, timeout=aiohttp.ClientTimeout(total=30)
            ) as r:
                if r.status != 200:
                    raise BeurerApiError(f"user HTTP {r.status}")
                return await r.json(content_type=None) or {}
        except aiohttp.ClientError as err:
            raise BeurerApiError(str(err)) from err

    async def get_records(self, history: bool = False, max_pages: int = 100) -> SyncResult:
        """Records of every category, newest first.

        Without `history` only the newest PAGE_SIZE entries per category are returned. With
        `history` older pages are fetched per category via endTime=<oldest id> (exclusive),
        which returns the complete history of the account. The cloud also returns pages with
        fewer than PAGE_SIZE entries while older ones exist, so paging only stops at an empty
        page, a cursor that does not move or `max_pages`.
        """
        result = SyncResult()
        pages: dict[str, tuple[int, int | None]] = {}  # category -> (raw count, oldest id)
        self._merge(result, await self._sync(), pages)
        if history:
            for category in list(pages):
                _, oldest = pages[category]
                fetched = 1
                while oldest is not None and fetched < max_pages:
                    sub: dict[str, tuple[int, int | None]] = {}
                    self._merge(result, await self._sync(oldest), sub, only=category)
                    _, new_oldest = sub.get(category, (0, None))
                    if new_oldest is None or new_oldest >= oldest:
                        break
                    oldest = new_oldest
                    fetched += 1
        for category, recs in result.records.items():
            unique = {str(r.get("id")): r for r in recs if str(r.get("id")) not in result.deleted[category]}
            result.records[category] = sorted(unique.values(), key=_sort_key, reverse=True)
        return result

    @staticmethod
    def _merge(
        result: SyncResult, raw: dict[str, Any], pages: dict[str, tuple[int, int | None]], only: str | None = None
    ) -> None:
        for category, block in raw.items():
            if not isinstance(block, dict) or (only and category != only):
                continue
            data = [r for r in block.get("data") or [] if isinstance(r, dict)]
            ids = []
            for r in data:
                try:
                    ids.append(int(r.get("id")))
                except (TypeError, ValueError):
                    pass
            pages[category] = (len(data), min(ids) if ids else None)
            result.records.setdefault(category, []).extend(data)
            result.deleted.setdefault(category, set()).update(
                str(d.get("id") if isinstance(d, dict) else d) for d in block.get("deleted") or []
            )


@dataclass
class SyncResult:
    # category -> records, newest first (deleted entries removed)
    records: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # category -> ids reported as deleted
    deleted: dict[str, set[str]] = field(default_factory=dict)
