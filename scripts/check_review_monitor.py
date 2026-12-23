"""Standalone GitHub check. The ship watch never imports this module."""

import sys

from watchdog import fetch_json

BASE = "https://api-production-e2bc7.up.railway.app/api/v1/health"


def main() -> int:
    failed = False
    for name in ("review", "digest", "monitoring"):
        status, body = fetch_json(f"{BASE}/{name}", 20)
        if status != 200 or body != {"status": "ok"}:
            print(f"{name} check needs attention")
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
