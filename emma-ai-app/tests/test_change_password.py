"""Change-password: verify current, update via Supabase Auth (offline)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.deps import AuthCtx, get_ctx
from api.main import app
from api.routers import auth as auth_router
from emma_core.models import Profile
from emma_core.services import auth as auth_svc


class FakeAuthClient:
    def __init__(self):
        self.auth = self
        self.updated = None
        self.session_set = None

    def set_session(self, access_token, refresh_token):
        self.session_set = (access_token, refresh_token)

    def update_user(self, attributes):
        self.updated = attributes
        return SimpleNamespace(user=SimpleNamespace(id="u1"))


def test_change_password_verifies_current_then_updates(monkeypatch):
    client = FakeAuthClient()
    session = SimpleNamespace(access_token="at", refresh_token="rt")
    monkeypatch.setattr(auth_svc, "sign_in",
                        lambda email, pw: (client, session))
    auth_svc.change_password("a@example.com", "old-password", "new-password-1")
    assert client.session_set == ("at", "rt")
    assert client.updated == {"password": "new-password-1"}


def test_change_password_wrong_current_never_updates(monkeypatch):
    def bad_sign_in(email, pw):
        raise RuntimeError("invalid credentials")
    monkeypatch.setattr(auth_svc, "sign_in", bad_sign_in)
    with pytest.raises(auth_svc.CurrentPasswordError):
        auth_svc.change_password("a@example.com", "wrong", "new-password-1")


def test_change_password_update_rejection_is_generic(monkeypatch):
    client = FakeAuthClient()

    def reject(attributes):
        raise RuntimeError("weak password: leaked detail")
    client.update_user = reject
    session = SimpleNamespace(access_token="at", refresh_token="rt")
    monkeypatch.setattr(auth_svc, "sign_in",
                        lambda email, pw: (client, session))
    with pytest.raises(auth_svc.PasswordUpdateError) as excinfo:
        auth_svc.change_password("a@example.com", "old-password", "new-password-1")
    assert "leaked detail" not in str(excinfo.value)


def _ctx(role="FRONTLINE", email="staff@example.com"):
    return AuthCtx(
        token="t", client=object(),
        profile=Profile(id="p1", facility_id="f1", email=email, role=role),
    )


@pytest.fixture
def client():
    app.dependency_overrides[get_ctx] = lambda: _ctx()
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.pop(get_ctx, None)


def test_change_password_endpoint_staff_and_manager(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        auth_router, "change_password",
        lambda email, current, new: calls.append((email, current, new)))
    for role in ("FRONTLINE", "OWNER"):
        app.dependency_overrides[get_ctx] = lambda role=role: _ctx(role=role)
        response = client.post("/auth/change-password", json={
            "current_password": "old-password",
            "new_password": "new-password-1",
        })
        assert response.status_code == 200
        assert response.json() == {"ok": True}
    assert calls == [("staff@example.com", "old-password", "new-password-1")] * 2


def test_change_password_endpoint_errors(client, monkeypatch):
    def wrong_current(email, current, new):
        raise auth_svc.CurrentPasswordError("current password is incorrect")
    monkeypatch.setattr(auth_router, "change_password", wrong_current)
    response = client.post("/auth/change-password", json={
        "current_password": "wrong", "new_password": "new-password-1",
    })
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "current_password_incorrect"

    # Validation: too short, and same as current.
    for body in (
        {"current_password": "old-password", "new_password": "short"},
        {"current_password": "same-password", "new_password": "same-password"},
    ):
        response = client.post("/auth/change-password", json=body)
        assert response.status_code == 422

    # No email linked to the profile.
    app.dependency_overrides[get_ctx] = lambda: _ctx(email=None)
    response = client.post("/auth/change-password", json={
        "current_password": "old-password", "new_password": "new-password-1",
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "no_email"
