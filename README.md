# Distributed rate limiter

[![Tests](https://github.com/mahadsheikh644-ui/ratelimiter/actions/workflows/ci.yml/badge.svg)](https://github.com/mahadsheikh644-ui/ratelimiter/actions/workflows/ci.yml)

**One request limit, shared by every copy of an API.** Built with Redis, a Lua script and Python,
with a ready-made FastAPI dependency.

If three API copies each count requests in their own memory, a limit of 100 lets 300 through. Here
they all ask Redis, and the check runs there as a Lua script.

```
client -> Nginx -> API copy 1, 2 or 3 -> Lua script in Redis -> allowed, or 429
```

## Why Lua

A limiter reads the count, decides, and writes it back. As separate commands, several servers can
read the same "1 left" and all say yes. Redis runs a script as one step, so nothing gets in between.

`scripts/race.py` shows it. Four processes send 1,000 requests at once against a limit of 100:

| | Allowed |
|---|---|
| Separate Redis commands | 1,000 |
| Lua script | **100** |

## Use it

```python
from fastapi import Depends, FastAPI
from ratelimiter import Limit, RateLimiter, connect
from ratelimiter.fastapi import RateLimit, client_ip

limiter = RateLimiter(connect("redis://127.0.0.1:6379/0"))
SEARCH = Limit("search", capacity=10, per_second=1)  # bursts of 10, then 1 per second

app = FastAPI()

@app.get("/search", dependencies=[Depends(RateLimit(limiter, lambda r: (SEARCH, client_ip(r))))])
async def search(): ...
```

Refused requests get status 429 with `Retry-After`. `demo/app.py` also shows bigger limits for
customers with an API key, routes that cost more than one token, and a login that stays protected
when Redis is down.

## How it works

Each customer has a **token bucket**: it holds up to `capacity` tokens, refills at `per_second`, and
each request takes one. That allows short bursts and still holds a steady average.

| Part | Where |
|---|---|
| The check itself | `ratelimiter/token_bucket.lua` |
| Calling it from Python, and what to do when Redis is down | `ratelimiter/limiter.py` |
| FastAPI dependency, headers, caller's address | `ratelimiter/fastapi.py` |
| Demo: Nginx, three API copies, Redis | `demo/`, `compose.yml` |

**Design choices**

- **Redis's clock, not the servers'.** Server clocks can disagree, which would refill buckets wrongly.
- **Nothing runs in the background.** The refill is worked out from the time since the last request.
- **Idle customers disappear.** A bucket expires once it would be full again, because then it's the
  same as a new one.
- **Redis down?** By default requests go through, so the limiter can't take the API down with it. Set
  `fail_open=False` for logins and similar: those get a 503 until Redis is back. A Redis that doesn't
  answer holds a request for about 0.1 seconds, not longer.
- **Only known API keys count as customers.** Otherwise a caller could invent a new key per request
  and never reach a limit.
- **Keys and addresses are hashed** before they're used as names in Redis.

## Run the demo

```bash
docker compose up -d --build --wait
python -m scripts.demo        # 60 requests through Nginx: three copies, one shared limit
```

The API is at http://localhost:8003/docs. The other two scripts run inside a container:

```bash
docker compose exec api python -m scripts.race redis://redis:6379/15
docker compose exec api python -m scripts.bench redis://redis:6379/15
```

**Speed**, one Python process and Redis on the same laptop (4 cores, Docker in WSL):

| Requests at once | Decisions per second | Median | 99% under |
|---|---|---|---|
| 1 | about 1,900 | 0.4 ms | 1.7-2.7 ms |
| 10 | about 2,900 | 2.6 ms | 15-16 ms |
| 50 | about 3,000 | 13-16 ms | 31-54 ms |

## Test it

```bash
docker compose up -d redis
pip install -r requirements-dev.txt
pytest
```

27 tests run against real Redis, and empty its database 15. They cover bursts, refill, steady rate,
expiry, costs, 500 requests at once, four competing processes, a clock moved back, a forgotten
script, Redis down or silent, and the API's headers and status codes.

## Limits and next steps

- **Overload follows the fallback rule.** If all Redis connections stay busy for a second, it counts
  as Redis not answering, so by default those requests go through. Raise `connections` or `wait`, or
  use `fail_open=False`, where that matters.
- **One Redis server.** If it restarts, every bucket starts full again.
- **Clock changes.** If the Redis server's clock is set back, buckets stop refilling for about that
  long; if it jumps forward, they refill early, but never above `capacity`.
- **Headers on custom responses.** FastAPI adds the `X-RateLimit-*` headers to ordinary replies, but
  not when a route returns its own `Response` object. The limit and the 429 reply still work there.
- **Trust your proxy.** The caller's address is only right if the API can't be reached except
  through a proxy that sets `X-Forwarded-For` itself, as the demo's Nginx does.
- Not included: Redis Cluster testing, a sliding window option, an admin page.

## Need this on your API?

I can add limits per customer or plan to an API you already run, and slow down password guessing and
scraping.
