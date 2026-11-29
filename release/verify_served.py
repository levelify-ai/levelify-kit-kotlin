"""Read every listed file back from the public host and compare it with SHA256SUMS.

Usage: python3 -I verify_served.py BASE_URL SHA256SUMS [ATTEMPTS] [DELAY_SECONDS]

Each of the listed paths is fetched from BASE_URL/<path> without credentials.
A path passes when the response is 200 and the body's SHA-256 equals its line.
A 404 or a different body is retried (a cache may still hold an answer from
before the upload), up to ATTEMPTS tries (default 10) DELAY_SECONDS apart
(default 30). Any path still failing after that fails the run.
"""

import hashlib
import os
import sys
import time
import urllib.error
import urllib.request

USER_AGENT = "levelify-kit-release-check"


def fail(message):
    print(f"::error::verify-served: {message}")
    sys.exit(1)


def read_sums(sums_path):
    expected = {}
    with open(sums_path, "r", encoding="ascii") as handle:
        for line in handle.read().splitlines():
            digest, path = line.split("  ", 1)
            expected[path] = digest
    return expected


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, b""
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return f"no response ({error})", b""


def main(argv):
    if len(argv) not in (3, 4, 5):
        fail("usage: verify_served.py BASE_URL SHA256SUMS [ATTEMPTS] [DELAY_SECONDS]")
    base_url = argv[1].rstrip("/")
    expected = read_sums(argv[2])
    attempts = int(argv[3]) if len(argv) > 3 else 10
    delay = float(argv[4]) if len(argv) > 4 else 30.0

    results = {}
    pending = sorted(expected)
    for attempt in range(1, attempts + 1):
        still_pending = []
        for path in pending:
            status, body = fetch(f"{base_url}/{path}")
            digest = hashlib.sha256(body).hexdigest() if status == 200 else None
            if status == 200 and digest == expected[path]:
                results[path] = (len(body), digest)
            else:
                still_pending.append(path)
                print(f"attempt {attempt}: {path}: status {status}, SHA-256 {digest}")
        pending = still_pending
        if not pending:
            break
        if attempt < attempts:
            time.sleep(delay)

    if pending:
        fail(f"{len(pending)} file(s) are not served with the listed bytes after {attempts} tries: {pending}")

    lines = [
        f"## Served by {base_url}",
        "",
        f"All {len(expected)} files are served with the bytes in SHA256SUMS.",
        "",
        "| Path | Bytes | SHA-256 |",
        "| --- | ---: | --- |",
    ]
    for path in sorted(results):
        size, digest = results[path]
        lines.append(f"| `{path}` | {size} | `{digest}` |")
    record = "\n".join(lines) + "\n"
    print(record)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(record)


if __name__ == "__main__":
    main(sys.argv)
