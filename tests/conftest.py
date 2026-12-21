import os

import pytest

from ratelimiter import RateLimiter, connect

# Database 15 is emptied by the tests; the demo uses 0.
URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6380/15")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def redis(anyio_backend):
    # Few connections and long waits: on Windows, connecting into WSL can be slow.
    client = connect(URL, timeout=5, connections=10, wait=30)
    try:
        await client.flushdb()
    except Exception as exc:
        pytest.fail(f"These tests need Redis at {URL} (docker compose up -d redis): {exc}")
    yield client
    await client.aclose()


@pytest.fixture
async def limiter(redis):
    return RateLimiter(redis)
