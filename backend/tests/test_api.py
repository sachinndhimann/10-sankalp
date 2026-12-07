from app import auth
from app.routers import auth as auth_router

from .conftest import login


def test_requires_login(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/days", params={"start": "2026-12-01", "end": "2026-12-31"}).status_code == 401


def test_google_login_creates_user_and_session(client, monkeypatch):
    claims = {"sub": "g-123", "email": "s@gmail.com", "name": "Sachin", "picture": "https://x/p.png", "email_verified": True}
    monkeypatch.setattr(auth, "verify_google_token", lambda cred: claims)
    r = client.post("/api/auth/google", json={"credential": "x" * 20})
    assert r.status_code == 200 and r.json()["email"] == "s@gmail.com"
    assert client.get("/api/me").json()["name"] == "Sachin"
    # same Google account signs in again -> same user
    r2 = client.post("/api/auth/google", json={"credential": "y" * 20})
    assert r2.json()["id"] == r.json()["id"]
    client.post("/api/auth/logout")
    assert client.get("/api/me").status_code == 401


def test_bad_google_token_rejected(client):
    r = client.post("/api/auth/google", json={"credential": "not-a-real-token-at-all"})
    assert r.status_code == 401


def test_checkins_notes_and_diary(user_client):
    c = user_client
    assert c.put("/api/days/2026-12-07/sankalps/s1", json={"done": True}).json()["done"] is True
    c.put("/api/days/2026-12-07/sankalps/s4", json={"done": True, "note": "Gita ch. 2", "qty": 12})
    c.put("/api/days/2026-12-07/sankalps/s4", json={"note": "Gita ch. 2-3"})  # partial update keeps done and qty
    c.put("/api/days/2026-12-07/diary", json={"text": "A calm day."})
    days = c.get("/api/days", params={"start": "2026-12-01", "end": "2026-12-31"}).json()
    d = days["2026-12-07"]
    assert d["c"] == {"s1": True, "s4": True}
    assert d["n"] == {"s4": "Gita ch. 2-3"} and d["q"] == {"s4": 12}
    assert d["diary"] == "A calm day."
    assert c.put("/api/days/2026-12-07/sankalps/s99", json={"done": True}).status_code == 404
    assert c.put("/api/days/2026-13-07/sankalps/s1", json={"done": True}).status_code == 422
    notes = c.get("/api/notes").json()
    assert notes == [{"date": "2026-12-07", "sankalp_id": "s4", "note": "Gita ch. 2-3", "qty": 12.0}]


def test_expenses_and_food(user_client):
    c = user_client
    a = c.post("/api/expenses", json={"date": "2026-12-07", "amount": 450, "category": "Food", "note": "Groceries"}).json()
    c.post("/api/expenses", json={"date": "2026-12-06", "amount": 120.5, "category": "Nonsense"})
    c.post("/api/expenses", json={"date": "2026-11-30", "amount": 99, "category": "Travel"})
    m = c.get("/api/expenses", params={"month": "2026-12"}).json()
    assert m["total"] == 570.5 and m["by_category"] == {"Food": 450, "Other": 120.5}
    assert [i["date"] for i in m["items"]] == ["2026-12-07", "2026-12-06"]
    assert c.delete(f"/api/expenses/{a['id']}").status_code == 204
    assert c.get("/api/expenses", params={"month": "2026-12"}).json()["total"] == 120.5
    assert c.post("/api/expenses", json={"date": "2026-12-07", "amount": 0}).status_code == 422
    c.put("/api/food/2026-12", json={"add": "more fruit", "cut": "sugar"})
    assert c.get("/api/food/2026-12").json() == {"month": "2026-12", "add": "more fruit", "cut": "sugar"}


def test_progress_and_streaks(user_client):
    c = user_client
    for d in ("2026-12-05", "2026-12-06", "2026-12-07"):
        c.put(f"/api/days/{d}/sankalps/s1", json={"done": True})
    c.put("/api/days/2026-12-01/sankalps/s2", json={"done": True})
    p = c.get("/api/progress", params={"end": "2026-12-07", "days": 7}).json()
    s1 = next(s for s in p["sankalps"] if s["id"] == "s1")
    assert s1["current_streak"] == 3 and s1["best_streak"] == 3 and s1["kept_days"] == 3
    assert p["any_streak"] == 3 and p["kept_today"] == 1
    assert p["percent_kept"] == round(100 * 4 / 70)
    # today not kept yet: the streak still counts up to yesterday
    p2 = c.get("/api/progress", params={"end": "2026-12-08", "days": 7}).json()
    assert next(s for s in p2["sankalps"] if s["id"] == "s1")["current_streak"] == 3


def test_users_cannot_see_each_other(client):
    login(client, "a@example.com")
    e = client.post("/api/expenses", json={"date": "2026-12-07", "amount": 10}).json()
    client.put("/api/days/2026-12-07/diary", json={"text": "private"})
    login(client, "b@example.com")
    assert client.get("/api/expenses", params={"month": "2026-12"}).json()["items"] == []
    assert client.get("/api/days/2026-12-07/diary").json()["text"] == ""
    assert client.delete(f"/api/expenses/{e['id']}").status_code == 404


def test_backup_round_trip(user_client):
    c = user_client
    backup = {
        "2026-12": {
            "d": {"2026-12-07": {"c": {"s1": True, "s4": True}, "n": {"s4": "Upanishads"}, "q": {"s4": 8}, "diary": "Hello"}},
            "exp": [{"id": "abc123", "date": "2026-12-07", "amt": 300, "cat": "Giving", "note": "School books", "t": 1}],
            "food": {"add": "millets", "cut": "fried food"},
        }
    }
    r = c.post("/api/backup/restore", json=backup)
    assert r.status_code == 200 and r.json()["restored"] == {"days": 1, "expenses": 1, "food": 1}
    out = c.get("/api/backup").json()
    assert out["2026-12"]["d"]["2026-12-07"] == {"c": {"s1": True, "s4": True}, "n": {"s4": "Upanishads"}, "q": {"s4": 8.0}, "diary": "Hello"}
    assert out["2026-12"]["exp"] == [{"id": "abc123", "date": "2026-12-07", "amt": 300.0, "cat": "Giving", "note": "School books"}]
    assert out["2026-12"]["food"] == {"add": "millets", "cut": "fried food"}
    # restoring twice doesn't duplicate
    c.post("/api/backup/restore", json=backup)
    assert len(c.get("/api/backup").json()["2026-12"]["exp"]) == 1
    assert c.post("/api/backup/restore", json={"oops": {}}).status_code == 422


def test_dev_login_off_by_default(client, monkeypatch):
    monkeypatch.setattr(auth_router, "settings", type("S", (), {"allow_dev_login": False})())
    assert client.post("/api/auth/dev", json={"email": "x@example.com"}).status_code == 404
