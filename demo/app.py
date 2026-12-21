"""Demo API. Run several copies: they share the limits through Redis."""

import os
import socket

from fastapi import Depends, FastAPI, Request

from ratelimiter import Limit, RateLimiter, connect
from ratelimiter.fastapi import RateLimit, client_ip

ANONYMOUS = Limit("anonymous", capacity=10, per_second=1)
CUSTOMER = Limit("customer", capacity=50, per_second=10)
LOGIN = Limit("login", capacity=5, per_second=5 / 60)
API_KEYS = {"demo-key-1", "demo-key-2"}  # demo only: a real app looks these up

limiter = RateLimiter(connect(os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")))


def by_customer(request: Request) -> tuple[Limit, str]:
    # Only a key we know counts. Otherwise a caller could invent a new key for every request
    # and never reach a limit.
    key = request.headers.get("x-api-key", "")
    if key in API_KEYS:
        return CUSTOMER, key
    return ANONYMOUS, client_ip(request)


def login_by_ip(request: Request) -> tuple[Limit, str]:
    return LOGIN, client_ip(request)


app = FastAPI(title="Rate limiter demo")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/search", dependencies=[Depends(RateLimit(limiter, by_customer))])
async def search():
    return {"results": [], "served_by": socket.gethostname()}


@app.get("/report", dependencies=[Depends(RateLimit(limiter, by_customer, cost=5))])
async def report():
    """Heavier work, so it costs five tokens from the same bucket as /search."""
    return {"report": "ready", "served_by": socket.gethostname()}


@app.post("/login", dependencies=[Depends(RateLimit(limiter, login_by_ip, fail_open=False))])
async def login():
    """Blocked, not allowed, when Redis is down: guessing passwords must stay limited."""
    return {"status": "checked"}
