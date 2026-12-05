async def test_register_login_me(env):
    u = await env.user("alice")
    me = await u.get("/api/auth/me")
    assert me["username"] == "alice"
    r = await env.client.post("/api/auth/login", json={"username": "ALICE", "password": "password123"})
    assert r.status_code == 200 and r.json()["access_token"]
    acct = await u.account()
    assert acct["cash_available"] == 10_000_000 and acct["cash_locked"] == 0


async def test_duplicate_username_conflict(env):
    await env.user("bob")
    r = await env.client.post("/api/auth/register", json={"username": "BOB", "password": "password123"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "USERNAME_TAKEN"


async def test_wrong_password_and_missing_token(env):
    await env.user("carol")
    r = await env.client.post("/api/auth/login", json={"username": "carol", "password": "wrong-password"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_CREDENTIALS"
    r = await env.client.get("/api/portfolio")
    assert r.status_code == 401
    r = await env.client.get("/api/portfolio", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


async def test_validation_errors_use_envelope(env):
    r = await env.client.post("/api/auth/register", json={"username": "x", "password": "short"})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR" and err["request_id"] and err["details"]


async def test_bot_accounts_cannot_log_in(env):
    from sqlalchemy import text

    async with env.app.state.db.begin() as c:
        await c.execute(text("INSERT INTO users (username, password_hash, is_bot) VALUES ('mm_bot', 'x', true)"))
    r = await env.client.post("/api/auth/login", json={"username": "mm_bot", "password": "password123"})
    assert r.status_code == 401


async def test_demo_account(env):
    r = await env.client.post("/api/auth/demo")
    assert r.status_code == 201
    token = r.json()["access_token"]
    me = await env.client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["username"].startswith("demo_")


async def test_auth_rate_limit():
    from tests.conftest import running_app, truncate

    truncate()
    async with running_app(auth_rate_per_min=3) as (_, client):
        codes = [(await client.post("/api/auth/login", json={"username": "nobody", "password": "password123"}))
                 .status_code for _ in range(5)]
        assert codes[:3] == [401, 401, 401]
        assert codes[3] == 429
        r = await client.post("/api/auth/login", json={"username": "nobody", "password": "password123"})
        assert r.json()["error"]["code"] == "RATE_LIMITED" and "retry-after" in r.headers
