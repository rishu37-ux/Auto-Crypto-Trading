"""Feature 9: login, 2FA, roles."""
import base64
import os
import tempfile

import pytest

from app.auth import UserStore, totp, verify_totp
from app.memory import BrainMemory

_tmp = tempfile.mkdtemp()
os.environ.update(DB_PATH=f"{_tmp}/t.db", BROKER_CONFIG_PATH=f"{_tmp}/cfg.json",
                  DASHBOARD_USER="boss", DASHBOARD_PASSWORD="supersecret1")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def test_totp_rfc6238_vector():
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert totp(secret, at=59, digits=8) == "94287082"
    assert totp(secret, at=1111111109, digits=8) == "07081804"
    assert verify_totp(secret, totp(secret, at=1000), at=1029)
    assert not verify_totp(secret, "000000", at=1000) or totp(secret, at=1000) == "000000"


def test_user_store_rules():
    u = UserStore(BrainMemory(":memory:"))
    u.ensure_admin("admin", "password1")
    u.ensure_admin("other", "password2")  # dobara nahi banta
    assert [x["username"] for x in u.list()] == ["admin"]
    with pytest.raises(ValueError):
        u.create("ab", "password1")
    with pytest.raises(ValueError):
        u.create("viewer1", "short")
    v = u.create("Viewer1", "password1")
    assert v["username"] == "viewer1" and v["role"] == "viewer"
    admin = u.get_by_name("admin")
    with pytest.raises(ValueError):
        u.delete(admin["id"], admin["id"])
    u.delete(v["id"], admin["id"])


def test_lockout_after_failures():
    u = UserStore(BrainMemory(":memory:"))
    u.ensure_admin("admin", "password1")
    for _ in range(5):
        with pytest.raises(PermissionError):
            u.authenticate("admin", "wrong", key="ip")
    with pytest.raises(PermissionError, match="5 minute"):
        u.authenticate("admin", "password1", key="ip")


def test_api_login_roles_and_2fa():
    with TestClient(app) as c:
        assert c.get("/", follow_redirects=False).status_code == 303
        assert c.get("/api/state").status_code == 401
        assert c.post("/api/login", json={"username": "boss", "password": "nope"}).status_code == 401
        r = c.post("/api/login", json={"username": "boss", "password": "supersecret1"})
        assert r.status_code == 200 and "session" in r.cookies
        assert c.get("/api/state").status_code == 200
        assert c.get("/").status_code == 200

        # viewer: dekh sakta hai, trade nahi
        assert c.post("/api/users", json={"username": "family", "password": "viewonly1"}).status_code == 200
        v = TestClient(app)
        v.post("/api/login", json={"username": "family", "password": "viewonly1"})
        assert v.get("/api/state").status_code == 200
        r = v.post("/api/plans", json={"side": "BUY", "entry": 1, "stoploss": 0.5, "target": 2, "quantity": 1})
        assert r.status_code == 403
        assert v.get("/api/users").status_code == 403

        # 2FA
        secret = c.post("/api/2fa/setup").json()["secret"]
        assert c.post("/api/2fa/enable", json={"otp": "000000" if totp(secret) != "000000" else "111111"}).status_code == 400
        assert c.post("/api/2fa/enable", json={"otp": totp(secret)}).status_code == 200
        n = TestClient(app)
        r = n.post("/api/login", json={"username": "boss", "password": "supersecret1"})
        assert r.status_code == 401 and r.json()["detail"]["need_otp"]
        r = n.post("/api/login", json={"username": "boss", "password": "supersecret1", "otp": totp(secret)})
        assert r.status_code == 200
        # 2FA user basic-auth se nahi
        assert TestClient(app).get("/api/state", auth=("boss", "supersecret1")).status_code == 401
        # viewer basic auth (scripts) chalta hai
        assert TestClient(app).get("/api/state", auth=("family", "viewonly1")).status_code == 200

        # logout
        n.post("/api/logout")
        assert n.get("/api/state").status_code == 401
        # PWA files bina login
        assert TestClient(app).get("/manifest.webmanifest").status_code == 200
        assert TestClient(app).get("/sw.js").status_code == 200


def test_healthz_public_and_ops_endpoints():
    with TestClient(app) as c:
        r = c.get("/healthz")  # bina login (uptime monitor ke liye), koi data nahi
        assert r.status_code in (200, 503) and set(r.json()) == {"ok"}
        assert c.get("/api/ops").status_code == 401
        assert c.get("/api/backups/brain_memory-2026-01-01.db").status_code == 403
        r = c.post("/api/login", json={"username": "boss", "password": "supersecret1"})
        if r.status_code == 401:  # pichhle test ne 2FA on kiya
            from app.main import users
            sec = users.get_by_name("boss")["totp_secret"]
            r = c.post("/api/login", json={"username": "boss", "password": "supersecret1", "otp": totp(sec)})
        assert r.status_code == 200
        o = c.get("/api/ops").json()
        assert {"reconcile", "backups", "heartbeat", "pending_orders", "rules", "open_urls"} <= set(o)
        b = c.post("/api/backup/now").json()
        assert b["ok"] and b["name"].startswith("brain_memory-")
        assert c.get(f"/api/backups/{b['name']}").status_code == 200
        assert c.get("/api/backups/..%2Fcfg.json").status_code in (403, 404)
        assert c.post("/api/reconcile").json()["status"] in ("ok", "mismatch", "error")
        assert c.post("/api/heartbeat/test").status_code == 400  # URL set nahi
        bad = c.post("/api/broker/config", json={"symbol_rules": "{oops"})
        assert bad.status_code == 400
        ok = c.post("/api/broker/config", json={"symbol_rules": '{"btcusdt": {"qty_step": 0.001}}'})
        assert ok.status_code == 200 and "BTCUSDT" in ok.json()["symbol_rules"]
        c.post("/api/broker/config", json={"symbol_rules": ""})


def test_open_url_banner(monkeypatch):
    from app.main import open_urls
    monkeypatch.delenv("CODESPACE_NAME", raising=False)
    assert open_urls("8000")[0] == "http://localhost:8000/"
    monkeypatch.setenv("CODESPACE_NAME", "fuzzy-space-xyz")
    monkeypatch.setenv("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev")
    assert open_urls("8000") == ["https://fuzzy-space-xyz-8000.app.github.dev/"]
