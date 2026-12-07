from datetime import date, timedelta

from app.routers import voice
from tests.conftest import login

D = "2026-03-10"


import pytest  # noqa: E402


@pytest.fixture
def ai_key():
    from app.config import settings
    object.__setattr__(settings, "anthropic_api_key", "test-key")
    yield
    object.__setattr__(settings, "anthropic_api_key", "")


def mcp(client, token, method, params=None, id_=1):
    return client.post("/api/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}, headers={"Authorization": f"Bearer {token}"})


def make_token(c):
    r = c.post("/api/tokens", json={"name": "test"})
    assert r.status_code == 201
    return r.json()["token"]


def call(c, token, name, args=None):
    r = mcp(c, token, "tools/call", {"name": name, "arguments": args or {}}).json()["result"]
    return r["isError"], r["content"][0]["text"]


# ---- voice ----

def test_basic_parse_extracts_money_and_pages():
    p = voice.basic_parse("Spent 250 on lunch today and read 12 pages of the Gita", D)
    assert p.engine == "basic"
    assert p.expenses[0].amount == 250 and p.expenses[0].category == "Food"
    assert p.checkins[0].sankalp_id == "s4" and p.checkins[0].qty == 12
    assert "Gita" in p.diary


def test_voice_parse_then_commit(user_client):
    r = user_client.post("/api/voice/parse", json={"text": "spent 90 rupees on tea, read 5 pages", "date": D, "lang": "en"})
    assert r.status_code == 200
    prop = r.json()
    prop["diary"] = "A calm day."
    prop["wisdom"] = [{"text": "Drop by drop is the water pot filled.", "source": "Dhammapada"}]
    prop["food_cut"] = "sugar"
    assert user_client.post("/api/voice/commit", json=prop).json()["saved"] == {"checkins": 1, "expenses": 1, "diary": True, "wisdom": 1}
    day = user_client.get(f"/api/days?start={D}&end={D}").json()[D]
    assert day["c"]["s1"] and day["c"]["s2"] and day["c"]["s4"] and day["c"]["s5"]
    assert day["q"]["s4"] == 5 and day["diary"] == "A calm day."
    assert user_client.get("/api/food/2026-03").json()["cut"] == "sugar"
    # a second dictation appends to the diary instead of replacing it
    user_client.post("/api/voice/commit", json={"date": D, "diary": "Evening walk."})
    assert user_client.get(f"/api/days/{D}/diary").json()["text"] == "A calm day.\n\nEvening walk."


def test_voice_commit_ignores_unknown_sankalp(user_client):
    r = user_client.post("/api/voice/commit", json={"date": D, "checkins": [{"sankalp_id": "s99"}]})
    assert r.json()["saved"]["checkins"] == 0


def test_voice_requires_login(client):
    assert client.post("/api/voice/parse", json={"text": "hello", "date": D}).status_code == 401


# ---- tokens + MCP ----

def test_token_lifecycle_and_bearer_auth(user_client, client):
    t = make_token(user_client)
    listed = user_client.get("/api/tokens").json()
    assert len(listed) == 1 and "token" not in listed[0] and listed[0]["prefix"] == t[:16]
    from fastapi.testclient import TestClient
    from app.main import app
    anon = TestClient(app)
    assert anon.get("/api/me", headers={"Authorization": f"Bearer {t}"}).status_code == 200
    assert anon.get("/api/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    # a token cannot mint more tokens
    assert anon.post("/api/tokens", json={}, headers={"Authorization": f"Bearer {t}"}).status_code == 401
    assert user_client.delete(f"/api/tokens/{listed[0]['id']}").status_code == 204
    assert anon.get("/api/me", headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_mcp_needs_token(client):
    assert client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401


def test_mcp_handshake_and_tools(user_client):
    t = make_token(user_client)
    init = mcp(user_client, t, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"]
    assert user_client.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={"Authorization": f"Bearer {t}"}).status_code == 202
    names = {x["name"] for x in mcp(user_client, t, "tools/list").json()["result"]["tools"]}
    assert {"log_checkin", "add_expense", "write_diary", "get_today", "get_progress", "get_summary"} <= names
    assert mcp(user_client, t, "nope").json()["error"]["code"] == -32601


def test_mcp_writes_show_up_in_the_app(user_client):
    t = make_token(user_client)
    assert call(user_client, t, "log_checkin", {"sankalp_id": "s7", "note": "run", "qty": 30, "date": D})[0] is False
    assert call(user_client, t, "add_expense", {"amount": 120, "category": "Travel", "date": D})[0] is False
    assert call(user_client, t, "write_diary", {"text": "Good day", "date": D})[0] is False
    day = user_client.get(f"/api/days?start={D}&end={D}").json()[D]
    assert day["c"]["s7"] and day["q"]["s7"] == 30 and day["c"]["s2"] and day["c"]["s1"] and day["diary"] == "Good day"
    err, text = call(user_client, t, "log_checkin", {"sankalp_id": "zz"})
    assert err is True
    err, text = call(user_client, t, "get_today", {"date": D})
    assert err is False and '"kept": 3' in text


def test_mcp_is_scoped_to_its_owner(client):
    login(client, "a@example.com")
    ta = make_token(client)
    client.cookies.clear()
    login(client, "b@example.com")
    call(client, ta, "add_expense", {"amount": 10, "date": D})
    assert client.get("/api/expenses?month=2026-03").json()["total"] == 0  # b is signed in by cookie and sees none of a's data


# ---- reflection, recap, year ----

def seed(c):
    for d, sids in {"2026-03-01": ["s1", "s4"], "2026-03-02": ["s1", "s3"], "2026-03-03": ["s10"]}.items():
        for s in sids:
            c.put(f"/api/days/{d}/sankalps/{s}", json={"done": True, "qty": 10 if s == "s4" else None, "note": "x" if s in ("s3", "s10") else None})
    c.post("/api/expenses", json={"date": "2026-03-02", "amount": 500, "category": "Travel"})
    c.post("/api/expenses", json={"date": "2026-03-03", "amount": 200, "category": "Giving"})
    c.put("/api/food/2026-03", json={"add": "fruit", "cut": "sugar"})
    c.put("/api/food/2026-02", json={"add": "dal", "cut": "chips"})


def test_recap(user_client):
    seed(user_client)
    r = user_client.get("/api/recap/2026-03").json()
    assert r["travel"]["days"] == 1 and r["travel"]["spent"] == 500
    assert r["giving"]["days"] == 1 and r["giving"]["spent"] == 200
    assert r["pages_read"] == 10 and r["food"]["cut"] == "sugar" and r["food"]["previous"]["cut"] == "chips"


def test_reflection_falls_back_and_is_saved(user_client):
    seed(user_client)
    r = user_client.get("/api/reflection?period=month&end=2026-03-31").json()
    assert r["engine"] == "basic" and "sankalp" in r["text"].lower() and not r["saved"]
    assert user_client.get("/api/reflection?period=month&end=2026-03-31").json()["saved"] is True
    hi = user_client.get("/api/reflection?period=month&end=2026-03-31&lang=hi").json()
    assert "संकल्प" in hi["text"]


def test_year_review(user_client):
    seed(user_client)
    y = user_client.get("/api/year/2026").json()
    assert y["kept_total"] == 5 and y["best_streak"] == 3 and y["per_month"][2] == 5 and y["pages_read"] == 10


# ---- wisdom ----

def test_wisdom_journal_and_daily_line(user_client):
    d = user_client.get(f"/api/wisdom/daily?date={D}").json()
    assert d["mine"] is False and d["text"]
    w = user_client.post("/api/wisdom", json={"text": "Be steady.", "source": "A book", "date": D}).json()
    assert user_client.get(f"/api/days?start={D}&end={D}").json()[D]["c"]["s4"]
    assert user_client.get(f"/api/wisdom/daily?date={D}").json()["text"] == "Be steady."
    assert user_client.delete(f"/api/wisdom/{w['id']}").status_code == 204
    assert user_client.get("/api/wisdom").json() == []


# ---- shield ----

def test_shield_rules_and_streak(user_client):
    today = date.today()
    y1, y2, y3 = ((today - timedelta(days=n)).isoformat() for n in (3, 2, 1))
    for d in (y1, y3, today.isoformat()):
        user_client.put(f"/api/days/{d}/sankalps/s1", json={"done": True})
    assert user_client.get(f"/api/progress?end={today.isoformat()}&days=7").json()["any_streak"] == 2
    assert user_client.post("/api/shield", json={"date": today.isoformat()}).status_code == 400  # not today
    assert user_client.post("/api/shield", json={"date": y1}).status_code == 400  # day already counts
    # y2 is the gap; the shield may fall in another ISO week than today's, so only the first use is certain
    r = user_client.post("/api/shield", json={"date": y2})
    assert r.status_code == 200
    assert user_client.get(f"/api/progress?end={today.isoformat()}&days=7").json()["any_streak"] == 4
    assert user_client.post("/api/shield", json={"date": y2}).status_code in (400, 409)


# ---- prefs ----

def test_prefs(user_client):
    assert user_client.get("/api/prefs").json()["reminder_enabled"] is False
    r = user_client.put("/api/prefs", json={"tz": "Asia/Kolkata", "reminder_enabled": True, "reminder_time": "20:30", "season_theme": "monsoon"}).json()
    assert r["tz"] == "Asia/Kolkata" and r["reminder_time"] == "20:30" and r["season_theme"] == "monsoon"
    assert user_client.put("/api/prefs", json={"tz": "Mars/Base"}).status_code == 422
    assert user_client.put("/api/prefs", json={"reminder_time": "25:00"}).status_code == 422


def test_llm_parse_is_validated(user_client, monkeypatch, ai_key):
    from app import llm
    reply = '''Sure: {"checkins":[{"sankalp_id":"s4","qty":20,"note":"Gita"},{"sankalp_id":"s99"},{"sankalp_id":"s1"}],
      "expenses":[{"amount":-5},{"amount":60,"category":"Snacks","note":"chai"}],"diary":"Calm.","wisdom":[{"text":"Be steady"}],"food_cut":"sugar"}'''
    monkeypatch.setattr(llm, "complete", lambda *a, **k: reply)
    p = user_client.post("/api/voice/parse", json={"text": "anything", "date": D}).json()
    assert p["engine"] == "llm"
    assert [c["sankalp_id"] for c in p["checkins"]] == ["s4"]  # unknown id and s1 dropped
    assert p["expenses"] == [{"amount": 60.0, "category": "Other", "note": "chai"}]
    assert p["wisdom"][0]["text"] == "Be steady" and p["food_cut"] == "sugar"


def test_llm_garbage_falls_back(user_client, monkeypatch, ai_key):
    from app import llm
    monkeypatch.setattr(llm, "complete", lambda *a, **k: "no json here")
    assert user_client.post("/api/voice/parse", json={"text": "spent 10 on tea", "date": D}).json()["engine"] == "basic"
