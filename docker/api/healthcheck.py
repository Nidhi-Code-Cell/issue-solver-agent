"""Container health check: is the API answering, with its database connected?

Docker being unreachable does not make the API unhealthy: it still serves the website and the
history, and ``/health`` reports ``docker: unavailable`` for anyone who needs to know. A database
that cannot be reached does, because nothing works without it.
"""

import json
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/health"


def main() -> int:
    try:
        # /health may spend a few seconds asking Docker whether it is there.
        with urllib.request.urlopen(URL, timeout=15) as response:
            body = json.load(response)
    except (urllib.error.URLError, OSError, ValueError):
        return 1
    return 0 if body.get("database") == "connected" else 1


if __name__ == "__main__":
    sys.exit(main())
