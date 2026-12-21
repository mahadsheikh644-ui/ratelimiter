"""Four separate processes compete for one bucket of 100, with and without Lua.

Run: python -m scripts.race [redis url]
"""

import asyncio
import multiprocessing as mp
import sys
import uuid

from ratelimiter import Limit, RateLimiter, connect
from scripts import naive

PROCESSES, REQUESTS = 4, 250
LIMIT = Limit("race", capacity=100, per_second=0.001)  # next to no refill during the run


async def _requests(url: str, kind: str, who: str) -> int:
    redis = connect(url, timeout=5, connections=10, wait=30)
    limiter = RateLimiter(redis, prefix="race")

    async def one() -> bool:
        if kind == "lua":
            result = await limiter.check(LIMIT, who, fail_open=False)
            assert result.redis_ok, "Redis didn't answer"
            return result.allowed
        return await naive.check(redis, LIMIT, f"race:naive:{who}")

    allowed = sum(await asyncio.gather(*(one() for _ in range(REQUESTS))))
    await redis.aclose()
    return allowed


def _process(url, kind, who, barrier, results):
    barrier.wait()  # all start together
    try:
        results.put(asyncio.run(_requests(url, kind, who)))
    except Exception as exc:  # tell the parent, or it would wait for an answer that never comes
        results.put(repr(exc))


def run(url: str, kind: str) -> int:
    """How many of the requests were allowed in total."""
    context = mp.get_context("spawn")
    barrier, results, who = context.Barrier(PROCESSES), context.Queue(), uuid.uuid4().hex
    workers = [context.Process(target=_process, args=(url, kind, who, barrier, results))
               for _ in range(PROCESSES)]
    for worker in workers:
        worker.start()
    counts = [results.get(timeout=60) for _ in workers]
    for worker in workers:
        worker.join()
    if errors := [c for c in counts if isinstance(c, str)]:
        raise RuntimeError(f"{len(errors)} of {PROCESSES} processes failed: {errors[0]}")
    return sum(counts)


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "redis://127.0.0.1:6380/15"
    print(f"{PROCESSES} processes send {PROCESSES * REQUESTS} requests; the limit is {LIMIT.capacity}")
    for kind, label in (("naive", "Without Lua"), ("lua", "With Lua")):
        print(f"  {label:12} allowed {run(url, kind)}")
