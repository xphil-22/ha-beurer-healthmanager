"""Standalone check of the beurer HealthManager Pro cloud API (Python stdlib only).

Usage:  python tools/test_api.py [--us] [--raw]
Asks for e-mail and password (or reads BEURER_EMAIL / BEURER_PASSWORD from the environment),
logs in and prints what the cloud returns per category. Nothing is written to disk.
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

SSO = "https://sso.connect.beurer.com"
API = {"eu": "https://hmpro.connect.beurer.com", "us": "https://hmpro-us.connect.beurer.com"}
# Public OAuth client of the official app (identical for every user).
CLIENT_ID = "beurersso"
CLIENT_SECRET = "xm(n%TJe:~6s#5Sw"
SCOPE = "offline_access hmanager hmanagerus sso"


def _req(url: str, data: bytes | None, headers: dict) -> dict:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code} for {url}: {e.read()[:500]!r}", file=sys.stderr)
        raise SystemExit(1)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--us", action="store_true", help="use US backend")
    p.add_argument("--raw", action="store_true", help="dump the newest raw entry of every non-empty category")
    a = p.parse_args()

    email = os.environ.get("BEURER_EMAIL") or input("E-mail: ").strip()
    pw = os.environ.get("BEURER_PASSWORD") or getpass.getpass("Password: ")
    form = urllib.parse.urlencode({
        "grant_type": "password", "username": email, "password": pw,
        "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "scope": SCOPE, "version": 2,
    }).encode()
    tok = _req(f"{SSO}/connect/token", form, {"Content-Type": "application/x-www-form-urlencoded"})
    print(f"Login OK, token expires in {tok.get('expires_in')}s, refresh token: {'yes' if tok.get('refresh_token') else 'no'}")

    auth = {"Authorization": f"Bearer {tok['access_token']}", "Content-Type": "application/json"}
    res = _req(f"{API['us' if a.us else 'eu']}/api/v1.1/sync?takeCount=100", b"{}", auth)
    for category, block in res.items():
        data = (block or {}).get("data") or []
        if not data:
            continue
        data.sort(key=lambda r: int(r.get("id") or 0), reverse=True)
        fields = sorted({k for r in data for k, v in r.items() if v is not None})
        print(f"\n{category}: {len(data)} entries, fields: {', '.join(fields)}")
        if a.raw:
            print(json.dumps(data[0], indent=2))

    weights = sorted(((res.get("weight") or {}).get("data")) or [], key=lambda w: int(w["id"]), reverse=True)
    if weights:
        print("\nLatest weighings:")
    for w in weights[:10]:
        ts = dt.datetime.fromtimestamp(int(w["id"]))
        print(f"  {ts:%Y-%m-%d %H:%M}  {w.get('weight')} kg  BMI {w.get('bmi')}  fat {w.get('bodyFat')}%  "
              f"water {w.get('bodyWater')}%  muscle {w.get('musclePercentage')}%  unassigned={w.get('isUserUnknown')}")
    if not any((b or {}).get("data") for b in res.values()):
        print("No data found (wrong region? try --us)")


if __name__ == "__main__":
    main()
