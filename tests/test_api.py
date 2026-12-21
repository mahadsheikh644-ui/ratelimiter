import os

import httpx
import pytest
from fastapi import Request

from ratelimiter import RateLimiter, connect
from ratelimiter.fastapi import client_ip
from tests.conftest import URL

os.environ["REDIS_URL"] = URL
from demo import app as demo  # noqa: E402

pytestmark = pytest.mark.anyio
LIMITERS = [r.dependant.dependencies[0].call for r in demo.app.routes if getattr(r, "dependencies", None)]


@pytest.fixture
async def client(limiter, monkeypatch):
    for dependency in LIMITERS:
        monkeypatch.setattr(dependency, "limiter", limiter)
    transport = httpx.ASGITransport(app=demo.app, client=("203.0.113.9", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_headers_and_429(client):
    first = await client.get("/search")
    assert first.status_code == 200
    assert first.headers["x-ratelimit-limit"] == "10"
    assert first.headers["x-ratelimit-remaining"] == "9"
    replies = [await client.get("/search") for _ in range(12)]
    refused = replies[-1]
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "1"
    assert refused.json() == {"detail": "Too many requests"}


async def test_customers_get_their_own_bigger_limit(client):
    reply = await client.get("/search", headers={"X-API-Key": "demo-key-1"})
    assert reply.headers["x-ratelimit-limit"] == "50"
    other = await client.get("/search", headers={"X-API-Key": "demo-key-2"})
    assert other.headers["x-ratelimit-remaining"] == "49"


async def test_invented_keys_dont_escape_the_limit(client):
    codes = [(await client.get("/search", headers={"X-API-Key": f"fake-{i}"})).status_code for i in range(15)]
    assert 429 in codes


async def test_expensive_route_uses_the_same_bucket(client):
    assert (await client.get("/report")).headers["x-ratelimit-remaining"] == "5"
    assert (await client.get("/search")).headers["x-ratelimit-remaining"] == "4"


async def test_redis_down_search_stays_up_and_login_closes(client, monkeypatch):
    broken = RateLimiter(connect("redis://127.0.0.1:1/0"))
    for dependency in LIMITERS:
        monkeypatch.setattr(dependency, "limiter", broken)
    assert (await client.get("/search")).status_code == 200
    login = await client.post("/login")
    assert login.status_code == 503 and login.headers["retry-after"] == "1"


@pytest.mark.parametrize("host,expected", [
    ("203.0.113.9", "203.0.113.9"),
    ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
    ("::ffff:203.0.113.9", "203.0.113.9"),
    ("testclient", "testclient"),
])
async def test_client_ip(host, expected):
    assert client_ip(Request({"type": "http", "client": (host, 1)})) == expected
