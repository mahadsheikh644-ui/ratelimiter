"""Sends 60 quick requests through Nginx and shows which copy answered.

Run: python -m scripts.demo [address]
"""

import json
import sys
import urllib.error
import urllib.request
from collections import Counter


def main(base: str) -> int:
    served, statuses, last = Counter(), Counter(), {}
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"{base}/search", timeout=5) as reply:
                statuses[reply.status] += 1
                served[json.load(reply)["served_by"]] += 1
        except urllib.error.HTTPError as error:
            statuses[error.code] += 1
            last = error.headers
    print(f"60 requests, limit 10 + 1 per second: {statuses[200]} allowed, {statuses[429]} refused")
    for name, count in served.items():
        print(f"  copy {name} allowed {count}")
    if last:
        print(f"  refused requests say: Retry-After {last['Retry-After']} s")
    # Three separate limits would allow 30 or more.
    ok = len(served) == 3 and 10 <= statuses[200] < 20 and statuses[200] + statuses[429] == 60
    print("OK: three copies, one shared limit" if ok else "UNEXPECTED RESULT")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8003"))
