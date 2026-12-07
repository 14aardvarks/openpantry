import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "t.db"))
    from app import admin, auth, db, main, settings
    for m in (db, settings, auth, admin, main):
        importlib.reload(m)
    return TestClient(main.app), main, auth


def test_hash_roundtrip(env):
    _, _, auth = env
    h = auth.hash_password("hunter2hunter2")
    assert auth.check_password("hunter2hunter2", h)
    assert not auth.check_password("wrong", h)


def test_gated_until_setup_then_login(env):
    c, _, _ = env
    assert c.get("/api/ingredients").status_code == 401
    assert c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"}).status_code in (200, 201)
    assert c.get("/api/ingredients").status_code == 200
    c.post("/api/auth/logout")
    assert c.get("/api/ingredients").status_code == 401
    assert c.post("/api/auth/login", json={"username": "a", "password": "badbadbadbad"}).status_code == 401
    assert c.post("/api/auth/login", json={"username": "a", "password": "longenoughpw"}).status_code == 200


def test_setup_only_once(env):
    c, _, _ = env
    c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"})
    c.post("/api/auth/logout")
    assert c.post("/api/auth/setup", json={"username": "b", "password": "longenoughpw"}).status_code in (403, 409)


def test_admin_routes_need_admin(env):
    c, _, auth = env
    c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"})
    assert c.post("/api/admin/users", json={"username": "bob", "password": "longenoughpw"}).status_code == 201
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "bob", "password": "longenoughpw"})
    assert c.get("/api/admin/settings").status_code == 403


def test_last_admin_protected_and_secrets_write_only(env):
    c, _, _ = env
    c.post("/api/auth/setup", json={"username": "a", "password": "longenoughpw"})
    uid = c.get("/api/admin/users").json()[0]["id"]
    assert c.put(f"/api/admin/users/{uid}", json={"role": "user"}).status_code == 409
    c.put("/api/admin/settings", json={"values": {"claude_key": "sk-ant-xyz123456"}})
    s = c.get("/api/admin/settings").json()
    assert s["secrets_set"]["claude_key"] is True and "sk-ant" not in str(s)
    assert c.put("/api/admin/settings", json={"values": {"password_login": "0"}}).status_code == 409


def test_oidc_sign_in_roles_and_linking(env):
    c, _, auth = env
    conf = auth.oidc_config()
    r1 = auth.sign_in_oidc({"sub": "s1", "email": "m@x.com", "preferred_username": "m", "groups": ["admin"]}, conf)
    assert r1["role"] == "admin"
    r2 = auth.sign_in_oidc({"sub": "s1", "email": "m@x.com", "preferred_username": "m", "groups": ["user"]}, conf)
    assert r2["id"] == r1["id"] and r2["role"] == "user"
    r3 = auth.sign_in_oidc({"sub": "s2", "email": "o@x.com", "preferred_username": "m", "groups": ["user"]}, conf)
    assert r3["id"] != r1["id"] and r3["username"] != "m"
