"""Per-worker request budgets. The external gateway limits aggregate traffic."""
from threading import Lock
from time import monotonic
from hashlib import sha256
from fastapi import HTTPException, Request

_buckets = {}
_guard = Lock()


def auth_source(request: Request):
    # Use the ASGI peer. Do not parse untrusted forwarding headers here.
    if request.method == "POST":
        throttle("auth-source", request.client.host if request.client else "unknown", 120)


def throttle(action, identity, limit, window=60):
    key = (action, sha256(str(identity).strip().casefold().encode()).digest())
    now = monotonic()
    with _guard:
        if len(_buckets) >= 10000 and key not in _buckets:
            for item in [k for k, (until, _) in _buckets.items() if until <= now]:
                del _buckets[item]
            if len(_buckets) >= 10000:
                raise HTTPException(429, "Try again later.", headers={"Retry-After": "60"})
        until, count = _buckets.get(key, (0, 0))
        if now >= until:
            until, count = now + window, 0
        if count >= limit:
            raise HTTPException(429, "Try again later.", headers={"Retry-After": str(int(until - now) + 1)})
        _buckets[key] = until, count + 1
