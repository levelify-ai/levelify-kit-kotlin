"""Download the reviewed archive from the repository's draft release.

Usage: python3 -I fetch_archive.py REPOSITORY RELEASE_NAME ASSET_NAME OUT_FILE

Reads GITHUB_TOKEN, and GITHUB_API_URL (default https://api.github.com).
Passes only when exactly one release has RELEASE_NAME as its name or tag, that
release is still a draft (so the archive was never public on GitHub), and it
holds exactly one asset, ASSET_NAME. OUT_FILE must not exist yet. The digest
is checked by verify_bundle.py, not here.
"""

import json
import os
import sys
import urllib.request

MAX_PAGES = 10


def fail(message):
    print(f"::error::fetch-archive: {message}")
    sys.exit(1)


def request(url, token, accept):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "levelify-kit-release"})
    # Not sent on to a redirect target (the asset download redirects to signed storage).
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=60)


def main(argv):
    if len(argv) != 5:
        fail("usage: fetch_archive.py REPOSITORY RELEASE_NAME ASSET_NAME OUT_FILE")
    repository, release_name, asset_name, out_file = argv[1:]
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        fail("GITHUB_TOKEN is not set")
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if os.path.lexists(out_file):
        fail(f"{out_file} already exists")

    releases = []
    for page in range(1, MAX_PAGES + 1):
        with request(f"{api}/repos/{repository}/releases?per_page=100&page={page}", token, "application/vnd.github+json") as response:
            batch = json.load(response)
        releases.extend(batch)
        if len(batch) < 100:
            break

    matches = [r for r in releases if r.get("name") == release_name or r.get("tag_name") == release_name]
    if len(matches) != 1:
        fail(f"expected exactly one release named {release_name}, found {len(matches)}")
    release = matches[0]
    if release.get("draft") is not True:
        fail(f"release {release_name} is not a draft; the archive must not be public on GitHub")
    assets = release.get("assets") or []
    if [a.get("name") for a in assets] != [asset_name]:
        fail(f"release {release_name} must hold exactly one asset, {asset_name}; it holds {[a.get('name') for a in assets]}")
    asset = assets[0]
    if asset.get("state") != "uploaded":
        fail(f"asset {asset_name} is in state {asset.get('state')}, not uploaded")

    with request(f"{api}/repos/{repository}/releases/assets/{asset['id']}", token, "application/octet-stream") as response:
        data = response.read()
    with open(out_file, "xb") as handle:
        handle.write(data)
    print(f"downloaded {asset_name} from draft release {release_name}: {len(data)} bytes")


if __name__ == "__main__":
    main(sys.argv)
