"""Check the reviewed archive and unpack its files, or stop.

Usage: python3 -I verify_bundle.py ARCHIVE EXPECTED_SHA256 SHA256SUMS OUT_DIR

Passes only when all of these hold, and writes nothing to OUT_DIR otherwise:
  - the archive's SHA-256 equals EXPECTED_SHA256;
  - SHA256SUMS lists 40 distinct relative paths under ai/levelify/, one
    "<sha256>  <path>" line each;
  - the archive holds exactly those 40 paths as regular files, once each, and
    nothing else apart from the directories above them (no links, devices or
    other entries, no absolute or ".." paths);
  - every file's SHA-256 equals its line in SHA256SUMS;
  - every .md5, .sha1, .sha256 and .sha512 sidecar holds exactly the lowercase
    hex digest of its file.
OUT_DIR must not exist yet. The files are written from the archive's bytes;
nothing is rebuilt.
"""

import hashlib
import os
import re
import sys
import tarfile

EXPECTED_FILES = 40
PATH_RE = re.compile(r"^ai/levelify/[A-Za-z0-9._/-]+$")
LINE_RE = re.compile(r"^([0-9a-f]{64})  (\S+)$")
SIDECARS = {".md5": "md5", ".sha1": "sha1", ".sha256": "sha256", ".sha512": "sha512"}


def fail(message):
    print(f"::error::verify-bundle: {message}")
    sys.exit(1)


def safe_path(path):
    parts = path.split("/")
    return (
        PATH_RE.match(path) is not None
        and not path.startswith("/")
        and all(part not in ("", ".", "..") for part in parts)
    )


def read_sums(sums_path):
    with open(sums_path, "rb") as handle:
        raw = handle.read()
    if not raw.endswith(b"\n"):
        fail("SHA256SUMS must end with a line break")
    expected = {}
    for number, line in enumerate(raw.decode("ascii").split("\n")[:-1], start=1):
        match = LINE_RE.match(line)
        if match is None:
            fail(f"SHA256SUMS line {number} is not '<sha256>  <path>'")
        digest, path = match.groups()
        if not safe_path(path):
            fail(f"SHA256SUMS line {number} has a path outside ai/levelify/: {path}")
        if path in expected:
            fail(f"SHA256SUMS lists {path} twice")
        expected[path] = digest
    if len(expected) != EXPECTED_FILES:
        fail(f"SHA256SUMS lists {len(expected)} paths, not {EXPECTED_FILES}")
    return expected


def parent_dirs(paths):
    dirs = set()
    for path in paths:
        parts = path.split("/")[:-1]
        for end in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:end]))
    return dirs


def main(argv):
    if len(argv) != 5:
        fail("usage: verify_bundle.py ARCHIVE EXPECTED_SHA256 SHA256SUMS OUT_DIR")
    archive, expected_archive_sha, sums_path, out_dir = argv[1:]
    if re.fullmatch(r"[0-9a-f]{64}", expected_archive_sha) is None:
        fail("the expected archive SHA-256 must be 64 lowercase hex characters")
    if os.path.lexists(out_dir):
        fail(f"output directory {out_dir} already exists")

    with open(archive, "rb") as handle:
        archive_bytes = handle.read()
    actual_archive_sha = hashlib.sha256(archive_bytes).hexdigest()
    if actual_archive_sha != expected_archive_sha:
        fail(f"archive SHA-256 is {actual_archive_sha}, not the pinned {expected_archive_sha}")
    print(f"archive: {len(archive_bytes)} bytes, SHA-256 {actual_archive_sha} (matches the pin)")

    expected = read_sums(sums_path)
    allowed_dirs = parent_dirs(expected)

    contents = {}
    with tarfile.open(archive, mode="r:gz") as tar:
        for member in tar.getmembers():
            name = member.name[:-1] if member.isdir() and member.name.endswith("/") else member.name
            if not safe_path(name) and name not in allowed_dirs:
                fail(f"archive entry has an unsafe or unexpected path: {member.name}")
            if member.isdir():
                if name not in allowed_dirs:
                    fail(f"archive has a directory that holds no listed file: {member.name}")
                continue
            if not member.isreg():
                fail(f"archive entry is not a regular file: {member.name}")
            if name not in expected:
                fail(f"archive has a file that SHA256SUMS does not list: {name}")
            if name in contents:
                fail(f"archive holds {name} more than once")
            contents[name] = tar.extractfile(member).read()

    missing = sorted(set(expected) - set(contents))
    if missing:
        fail(f"archive lacks {len(missing)} listed file(s): {', '.join(missing)}")

    for path, digest in sorted(expected.items()):
        actual = hashlib.sha256(contents[path]).hexdigest()
        if actual != digest:
            fail(f"{path}: SHA-256 is {actual}, SHA256SUMS says {digest}")

    for path, data in sorted(contents.items()):
        for suffix, algorithm in SIDECARS.items():
            if path.endswith(suffix):
                primary = path[: -len(suffix)]
                if primary not in contents:
                    fail(f"{path} has no primary file {primary}")
                want = hashlib.new(algorithm, contents[primary]).hexdigest().encode("ascii")
                if data != want:
                    fail(f"{path} does not hold exactly the {algorithm} of {primary}")

    for path, data in sorted(contents.items()):
        target = os.path.join(out_dir, *path.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "xb") as handle:
            handle.write(data)
    print(f"verified: {len(contents)} files, each SHA-256 equal to SHA256SUMS; unpacked to {out_dir}")


if __name__ == "__main__":
    main(sys.argv)
