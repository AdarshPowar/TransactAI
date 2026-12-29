# backend/tests/test_auth.py
# Tests for the Phase 1 authentication and authorization implementation.

import pytest

@pytest.fixture
def client(isolated_api):
    return isolated_api[0]

@pytest.mark.usefixtures("isolated_api")
class TestJWTTokenCreation:
    def test_create_access_token_returns_string(self):
        from api.auth import create_access_token
        token = create_access_token(subject='test-user-123')
        assert isinstance(token, str)
        assert token.count('.') == 2

    def test_create_refresh_token_returns_string(self):
        from api.auth import create_refresh_token
        token = create_refresh_token(subject='test-user-456')
        assert isinstance(token, str)
        assert token.count('.') == 2

@pytest.mark.usefixtures("isolated_api")
class TestPasswordHashing:
    def test_hash_password_returns_string(self):
        from api.auth import hash_password
        hashed = hash_password('SecurePass123!')
        assert isinstance(hashed, str)
        assert hashed.startswith('$argon2id$')

    def test_verify_password_correct(self):
        from api.auth import hash_password, verify_password
        password = 'SecurePass123!'
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True

    def test_verify_password_incorrect(self):
        from api.auth import hash_password, verify_password
        password = 'SecurePass123!'
        hashed = hash_password(password)
        assert verify_password('WrongPassword', hashed) is False

class TestSignupEndpoint:
    def test_signup_success(self, client):
        response = client.post(
            client.app.url_path_for("signup"),
            json={'name': 'Test User', 'email': 'test@example.com', 'phone': '+12025550120', 'password': 'SecurePass123!'},
        )
        assert response.status_code == 201

    def test_signup_duplicate_email_400(self, client):
        client.post(client.app.url_path_for("signup"), json={'name': 'User One', 'email': 'dup@example.com', 'phone': '+12025550121', 'password': 'SecurePass123!'})
        response = client.post(client.app.url_path_for("signup"), json={'name': 'User Two', 'email': 'dup@example.com', 'phone': '+12025550122', 'password': 'SecurePass456!'})
        assert response.status_code == 400

class TestLoginEndpoint:
    def test_login_success(self, client):
        client.post(client.app.url_path_for("signup"), json={'name': 'Login User', 'email': 'login@example.com', 'phone': '+12025550123', 'password': 'SecurePass123!'})
        response = client.post(client.app.url_path_for("login"), json={'email': 'login@example.com', 'password': 'SecurePass123!'})
        assert response.status_code == 200

    def test_login_wrong_password_401(self, client):
        client.post(client.app.url_path_for("signup"), json={'name': 'Wrong Pass User', 'email': 'wrongpass@example.com', 'phone': '+12025550124', 'password': 'SecurePass123!'})
        response = client.post(client.app.url_path_for("login"), json={'email': 'wrongpass@example.com', 'password': 'WrongPassword!'})
        assert response.status_code == 401

class TestTokenValidation:
    def test_access_protected_endpoint_without_token_401(self, client):
        response = client.get(client.app.url_path_for("me"))
        assert response.status_code == 401

    def test_access_protected_endpoint_with_valid_token_200(self, client):
        signup_resp = client.post(client.app.url_path_for("signup"), json={'name': 'Me User', 'email': 'meuser@example.com', 'phone': '+12025550125', 'password': 'SecurePass123!'})
        token = signup_resp.json()['access_token']
        response = client.get(client.app.url_path_for("me"), headers={'Authorization': 'Bearer ' + token})
        assert response.status_code == 200

class TestRefreshTokenRotation:
    @pytest.fixture
    def account(self, isolated_api):
        http = isolated_api[0]
        credentials = {"email": "rotation@example.test", "password": "Fixture-password-123!"}
        response = http.post(http.app.url_path_for("signup"), json={
            **credentials, "name": "Rotation", "phone": "+12025550126",
        })
        assert response.status_code == 201
        return credentials, response.json()

    @staticmethod
    def exchange(http, token):
        return http.post(http.app.url_path_for("refresh"), json={"refresh_token": token})

    @staticmethod
    def login(http, credentials):
        response = http.post(http.app.url_path_for("login"), json=credentials)
        assert response.status_code == 200
        return response.json()["refresh_token"]

    def test_refresh_success(self, isolated_api, account, monkeypatch):
        from api import auth
        from api.config import ACCESS_TOKEN_EXPIRE_MINUTES

        http = isolated_api[0]
        credentials, signup_tokens = account
        now = auth._now_utc()
        monkeypatch.setattr(auth, "_now_utc", lambda: now)
        login_token = self.login(http, credentials)
        initial = signup_tokens["refresh_token"]
        response = self.exchange(http, initial)
        assert response.status_code == 200
        replacement = response.json()
        assert replacement["expires_in"] == ACCESS_TOKEN_EXPIRE_MINUTES * 60
        assert replacement["refresh_token"] != initial
        assert self.exchange(http, initial).status_code == 401

        me = http.app.url_path_for("me")
        profile = http.get(me, headers={"Authorization": "Bearer " + replacement["access_token"]})
        assert profile.status_code == 200 and profile.json()["email"] == credentials["email"]
        assert http.get(me, headers={"Authorization": "Bearer " + initial}).status_code == 401
        assert self.exchange(http, replacement["access_token"]).status_code == 401
        assert self.exchange(http, replacement["refresh_token"]).status_code == 200
        assert self.exchange(http, replacement["refresh_token"]).status_code == 401
        assert self.exchange(http, login_token).status_code == 200

    def test_concurrent_refresh_has_one_winner(self, isolated_api, account, monkeypatch):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from api.routers import auth as routes

        http = isolated_api[0]
        token = self.login(http, account[0])
        both_verified = Barrier(2)
        verify = routes.verify_password

        def verify_together(value, stored_hash):
            matches = verify(value, stored_hash)
            both_verified.wait(timeout=15)
            return matches

        with monkeypatch.context() as patch:
            patch.setattr(routes, "verify_password", verify_together)
            with ThreadPoolExecutor(max_workers=2) as pool:
                requests = [pool.submit(self.exchange, http, token) for _ in range(2)]
                responses = [request.result() for request in requests]
        assert sorted(response.status_code for response in responses) == [200, 401]
        winner = next(response for response in responses if response.status_code == 200)
        assert self.exchange(http, winner.json()["refresh_token"]).status_code == 200

    def test_failed_replacement_preserves_original(self, isolated_api, account, monkeypatch):
        from api.routers import auth as routes

        http = isolated_api[0]
        token = self.login(http, account[0])

        def issuance_failure(db, user_id):
            raise RuntimeError("simulated issuance failure")

        with monkeypatch.context() as patch:
            patch.setattr(routes, "_issue_token_pair", issuance_failure)
            with pytest.raises(RuntimeError, match="simulated issuance failure"):
                self.exchange(http, token)
        assert self.exchange(http, token).status_code == 200

    def test_legacy_refresh_token_consumed_once(self, isolated_api, account):
        import jwt
        from api.auth import decode_user_id, hash_password, _now_utc
        from api.config import JWT_ALGORITHM, JWT_SECRET_KEY, REFRESH_TOKEN_EXPIRE_DAYS
        from api.db import SessionLocal
        from api.models import RefreshToken

        http = isolated_api[0]
        user_id = decode_user_id(account[1]["access_token"])
        now = _now_utc()
        legacy = jwt.encode(
            {"sub": str(user_id), "iat": now, "exp": now + REFRESH_TOKEN_EXPIRE_DAYS * 86400},
            JWT_SECRET_KEY, algorithm=JWT_ALGORITHM,
        )
        # Historical issuers could store two differently salted hashes for one JWT.
        with SessionLocal.begin() as db:
            for _ in range(2):
                db.add(RefreshToken(user_id=user_id, token_hash=hash_password(legacy)))
        result = self.exchange(http, legacy)
        assert result.status_code == 200
        assert self.exchange(http, legacy).status_code == 401
        assert self.exchange(http, result.json()["refresh_token"]).status_code == 200

class TestLogoutEndpoint:
    def test_logout_success(self, client):
        signup_resp = client.post(client.app.url_path_for("signup"), json={'name': 'Logout Success', 'email': 'logout-success@example.com', 'phone': '+12025550127', 'password': 'SecurePass123!'})
        tokens = signup_resp.json()
        response = client.post(client.app.url_path_for("logout"), headers={'Authorization': 'Bearer ' + tokens['access_token']}, json={'refresh_token': tokens['refresh_token']})
        assert response.status_code == 200

class TestMissingAuthHeader:
    def test_missing_auth_header_401(self, client):
        response = client.get(client.app.url_path_for("me"))
        assert response.status_code == 401

    def test_empty_bearer_token_401(self, client):
        response = client.get(client.app.url_path_for("me"), headers={'Authorization': 'Bearer '})
        assert response.status_code == 401
