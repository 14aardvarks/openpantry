import importlib

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ai

TOOL_REPLY = {"content": [{"type": "tool_use", "name": "report_label", "input": {
    "name": "Soy Sauce", "brand": "Publix", "serving_label": "1 tbsp (15 mL)", "serving_size": 15, "basis_unit": "ml",
    "entered_per": "serving", "energy": 10, "protein": 2, "carbohydrate": 1, "sodium": 575, "fat": None}}]}


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_read_label_parses_tool_use_and_drops_nulls():
    seen = {}

    def h(req):
        seen["key"] = req.headers["x-api-key"]
        seen["body"] = req.read().decode()
        return httpx.Response(200, json=TOOL_REPLY)
    c = ai.read_label(b"\xff\xd8img", "image/jpeg", "sk-test", client(h))
    assert c["name"] == "Soy Sauce" and c["source"] == "claude_label" and c["entered_per"] == "serving"
    assert c["values"] == {"energy": 10, "protein": 2, "carbohydrate": 1, "sodium": 575}  # fat None dropped
    assert seen["key"] == "sk-test" and '"tool_choice"' in seen["body"]


@pytest.mark.parametrize("status,msg", [(401, "rejected the key"), (429, "rate limited"), (500, r"error \(500\)")])
def test_errors_are_readable(status, msg):
    with pytest.raises(ai.AIError, match=msg):
        ai.read_label(b"x", "image/png", "k", client(lambda r: httpx.Response(status, json={})))


def test_network_error_and_bad_inputs():
    def boom(req):
        raise httpx.ConnectError("down")
    with pytest.raises(ai.AIError, match="Could not reach"):
        ai.describe("tofu", "k", client(boom))
    with pytest.raises(ai.AIError, match="JPEG"):
        ai.read_label(b"x", "application/pdf", "k")
    with pytest.raises(ai.AIError, match="8 MB"):
        ai.read_label(b"x" * (ai.MAX_IMAGE + 1), "image/png", "k")
    with pytest.raises(ai.AIError, match="Describe"):
        ai.describe("  ", "k")


def test_no_draft_returned():
    with pytest.raises(ai.AIError, match="did not return"):
        ai.describe("tofu", "k", client(lambda r: httpx.Response(200, json={"content": [{"type": "text", "text": "hi"}]})))


def test_describe_is_flagged_as_estimate():
    reply = {"content": [{"type": "tool_use", "name": "x", "input": {"name": "Tofu", "basis_unit": "g", "entered_per": "100",
                                                                     "energy": 76}}]}
    c = ai.describe("firm tofu", "k", client(lambda r: httpx.Response(200, json=reply)))
    assert c["source"] == "claude_estimate"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PANTRY_DB", str(tmp_path / "t.db"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from app import db, main, settings
    importlib.reload(db); importlib.reload(settings); importlib.reload(ai); importlib.reload(main)
    c = TestClient(main.app)
    assert c.post("/api/auth/setup", json={"username": "admin", "password": "correct horse battery"}).status_code in (200, 201)
    return c, main


def test_endpoints_need_a_key_then_use_it(api, monkeypatch):
    c, main = api
    assert c.get("/api/claude/status").json() == {"configured": False, "personal": False}
    assert c.post("/api/claude/describe", json={"text": "tofu"}).status_code == 400

    assert c.put("/api/claude/key", json={"key": "sk-ant-1234567890"}).status_code == 204
    assert c.get("/api/claude/status").json() == {"configured": True, "personal": True}

    monkeypatch.setattr(main.ai, "describe", lambda text, key, client=None: {"name": "Tofu", "source": "claude_estimate",
                                                                             "values": {}, "key_seen": key})
    r = c.post("/api/claude/describe", json={"text": "tofu"})
    assert r.status_code == 200 and r.json()["candidate"]["key_seen"] == "sk-ant-1234567890"

    monkeypatch.setattr(main.ai, "read_label", lambda data, mt, key, client=None: {"name": "L", "len": len(data), "mt": mt})
    r = c.post("/api/claude/label", files={"image": ("a.jpg", b"abc", "image/jpeg")})
    assert r.json()["candidate"] == {"name": "L", "len": 3, "mt": "image/jpeg"}

    assert c.delete("/api/claude/key").status_code == 204
    assert c.get("/api/claude/status").json()["configured"] is False


def test_key_is_stored_encrypted(api):
    c, main = api
    c.put("/api/claude/key", json={"key": "sk-ant-secretsecret"})
    raw = main.db.connect().execute("select value from settings where key like 'user:%claude_key'").fetchone()[0]
    assert "secretsecret" not in raw


def test_admin_can_switch_global_key_off_per_user(api, monkeypatch):
    c, main = api
    from app import settings
    settings.put("claude_key", "sk-global-key-123456", secret=True)
    assert c.get("/api/claude/status").json()["configured"] is True
    uid = main.db.connect().execute("select id from users").fetchone()[0]
    assert c.put(f"/api/admin/users/{uid}", json={"global_claude_off": True}).status_code == 200
    assert c.get("/api/claude/status").json()["configured"] is False
    c.put("/api/claude/key", json={"key": "sk-personal-key-123"})
    assert c.get("/api/claude/status").json()["personal"] is True
