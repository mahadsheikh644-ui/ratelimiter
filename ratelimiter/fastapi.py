"""Use the limiter as a FastAPI dependency."""

import ipaddress
import math
from collections.abc import Callable

from fastapi import HTTPException, Request, Response

from ratelimiter.limiter import Limit, RateLimiter


def client_ip(request: Request) -> str:
    """The caller's address. An IPv6 customer usually gets a whole /64 block, so the block
    counts as one caller; otherwise they'd have a fresh limit for every address in it."""
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network((address, 64), strict=False))
    return host


class RateLimit:
    """`Depends(RateLimit(limiter, choose))`, where `choose(request)` returns the limit to use
    and who the request counts against."""

    def __init__(self, limiter: RateLimiter, choose: Callable[[Request], tuple[Limit, str]],
                 cost: int = 1, fail_open: bool = True):
        self.limiter, self.choose, self.cost, self.fail_open = limiter, choose, cost, fail_open

    async def __call__(self, request: Request, response: Response) -> None:
        limit, who = self.choose(request)
        result = await self.limiter.check(limit, who, self.cost, self.fail_open)
        if not result.redis_ok:
            if result.allowed:
                return
            raise HTTPException(503, "Try again in a moment", headers={"Retry-After": "1"})
        headers = {"X-RateLimit-Limit": str(limit.capacity),
                   "X-RateLimit-Remaining": str(result.remaining),
                   "X-RateLimit-Reset": str(math.ceil(result.reset_after))}
        if not result.allowed:
            # Whole seconds, rounded up: retrying after this long always works.
            headers["Retry-After"] = str(math.ceil(result.retry_after))
            raise HTTPException(429, "Too many requests", headers=headers)
        response.headers.update(headers)
