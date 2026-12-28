"""Live HTTP checks for the Phase 2 mobile audit. Always use disposable PostgreSQL."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
from threading import Thread
import time

import httpx
import pytest


MOBILE = Path(__file__).resolve().parents[2] / "frontend" / "transact_ai_mobile"
USERS = (("alice", "+12025550101", 12.50), ("bob", "+12025550102", 41.00))


@pytest.fixture
def live_api(postgres_cluster, isolated_api):
    import uvicorn

    app = isolated_api[0].app
    requests = []

    async def observed_app(scope, receive, send):
        async def observed_send(message):
            if message["type"] == "http.response.start":
                authorization = dict(scope["headers"]).get(b"authorization", b"")
                requests.append((scope["method"], scope["path"], message["status"],
                                 authorization.lower().startswith(b"bearer ")))
            await send(message)
        await app(scope, receive, observed_send)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(observed_app, lifespan="off", log_level="error", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    pytest.fail("The loopback API server did not start")
                time.sleep(0.05)
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as http:
                yield http, app.url_path_for, requests
        finally:
            server.should_exit = True
            thread.join(timeout=20)
            assert not thread.is_alive()


def signup_body(name, phone):
    return dict(name=name, email=f"{name}@example.test", phone=phone, password="Fixture-password-123!")


def test_two_users_rotate_and_read_their_own_writes(live_api):
    http, route, _ = live_api
    sessions = {}
    for name, phone, amount in USERS:
        signup = http.post(route("signup"), json=signup_body(name, phone))
        assert signup.status_code == 201
        old = signup.json()["refresh_token"]
        rotated = http.post(route("refresh"), json={"refresh_token": old})
        assert rotated.status_code == 200
        pair = rotated.json()
        assert pair["refresh_token"] != old
        assert http.post(route("refresh"), json={"refresh_token": old}).status_code == 401
        headers = {"Authorization": "Bearer " + pair["access_token"]}
        saved = http.post("/manual-category", headers=headers, json={
            "message": f"{name} purchase", "category": "Food", "amount": amount,
            "receiver": "Store", "clean_text": f"{name} purchase",
        })
        assert saved.status_code == 200 and saved.json()["status"] == "saved_with_feedback"
        sessions[name] = pair["refresh_token"]

    for name, _, amount in USERS:
        rotated = http.post(route("refresh"), json={"refresh_token": sessions[name]})
        assert rotated.status_code == 200
        headers = {"Authorization": "Bearer " + rotated.json()["access_token"]}
        profile = http.get(route("me"), headers=headers)
        assert profile.status_code == 200 and profile.json()["email"] == f"{name}@example.test"
        listing = http.get("/transactions", params={"limit": 30}, headers=headers)
        assert listing.status_code == 200
        assert [(r["raw_text"], r["amount"]) for r in listing.json()["results"]] == [("[not retained]", amount)]
        summary = http.get("/summary", headers=headers)
        assert summary.status_code == 200
        assert summary.json()["total_transactions"] == 1 and summary.json()["total_spent"] == amount
        print(f"{name}: fresh rotation 200, old token 401, replacement rotation 200, own row and total {amount:.2f}")


def test_flutter_http_service_against_live_api(live_api, monkeypatch):
    """Exercise the production Dart client with two independent stores and one shared device."""
    from api import auth
    from api.routers import auth as routes

    http, route, requests = live_api
    dart = os.environ.get("PHASE2_DART") or shutil.which("dart")
    config = Path(os.environ.get("PHASE2_DART_PACKAGES", MOBILE / ".dart_tool" / "package_config.json"))
    if not dart or not config.is_file():
        pytest.skip("Dart and the resolved Flutter package configuration are required")

    # The real issuer signs an already expired access token at signup. All
    # refresh tokens and all subsequent access tokens use the normal lifetimes.
    issued = set()

    def issue_access(user_id):
        if user_id in issued:
            return auth.create_access_token(user_id)
        issued.add(user_id)
        with monkeypatch.context() as patch:
            patch.setattr(auth, "ACCESS_TOKEN_EXPIRE_MINUTES", -1)
            return auth.create_access_token(user_id)

    monkeypatch.setattr(routes, "create_access_token", issue_access)
    result = subprocess.run(
        [dart, f"--packages={config}", str(MOBILE / "test/probes/phase2_http.dart"), str(http.base_url.port)],
        capture_output=True, text=True, timeout=120,
    )
    print(result.stdout)
    assert result.returncode == 0, result.stderr
    # Each burst of expired reads must trigger exactly one rotation per user.
    # The third successful exchange verifies the other Bob session survived logout.
    assert requests.count(("POST", route("refresh"), 200, False)) == 3
    assert requests.count(("POST", route("signup"), 201, False)) == 2
    assert requests.count(("POST", route("logout"), 200, True)) == 2
    assert requests.count(("POST", "/manual-category", 200, True)) == 4
    assert requests.count(("POST", "/classify", 200, True)) == 2
    assert requests.count(("POST", route("delete_account"), 403, True)) == 1
    assert requests.count(("POST", route("delete_account"), 200, True)) == 1
    for method, path, status, bearer in requests:
        if path in ("/summary", "/transactions", "/manual-category", "/classify", route("me")):
            assert bearer
