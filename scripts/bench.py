"""How long one decision takes. Run: python -m scripts.bench [redis url]"""

import asyncio
import sys
import time

from ratelimiter import Limit, RateLimiter, connect

LIMIT = Limit("bench", capacity=1000, per_second=1000)


async def measure(limiter: RateLimiter, at_once: int, total: int = 20_000):
    times, failed = [], 0

    async def worker(n: int):
        nonlocal failed
        for i in range(total // at_once):
            start = time.perf_counter()
            result = await limiter.check(LIMIT, f"customer-{(n * 7919 + i) % 1000}")
            times.append((time.perf_counter() - start) * 1000)
            failed += not result.redis_ok

    start = time.perf_counter()
    await asyncio.gather(*(worker(n) for n in range(at_once)))
    seconds = time.perf_counter() - start
    times.sort()
    print(f"{at_once:3} at once: {len(times) / seconds:7,.0f} decisions/s, "
          f"median {times[len(times) // 2]:.2f} ms, 99% under {times[int(len(times) * 0.99)]:.2f} ms, "
          f"{failed} without an answer")


async def main(url: str):
    redis = connect(url)
    limiter = RateLimiter(redis, prefix="bench")
    for at_once in (1, 10, 50):
        await measure(limiter, at_once)
    await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "redis://127.0.0.1:6380/15"))
