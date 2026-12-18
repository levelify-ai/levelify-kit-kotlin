"""Upload the verified files to the bucket with create-only writes.

Usage: python3 -I upload_bundle.py FILES_DIR SHA256SUMS ENDPOINT_URL BUCKET [--published SHA256SUMS ...]

Uses the AWS CLI's S3 API (R2 is S3-compatible); credentials come from the
AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY environment variables.

  1. FILES_DIR must hold exactly the files SHA256SUMS lists, with those digests.
     Any --published list must exist, parse, and be disjoint from SHA256SUMS.
  2. It lists every key under ai/levelify/ in the bucket. A key not in
     SHA256SUMS or a --published list stops the run. Every key in a --published
     list must already be in the bucket with its listed SHA-256 and is left
     alone. A SHA256SUMS key that already exists is downloaded and compared:
     different bytes stop the run, equal bytes are left alone. All of this
     happens before the first write, so a stop writes nothing.
  3. It uploads only the missing SHA256SUMS files, each with If-None-Match: *
     (R2 refuses the write with 412 if the key exists by then) and Content-MD5
     (R2 refuses bytes that arrive changed). Version directories go first,
     maven-metadata.xml and its sidecars last. A refused write stops the run.
  4. It lists the bucket again: the keys under ai/levelify/ must equal
     SHA256SUMS plus every --published list.
So a rerun after a partial run uploads only what is missing, and no run ever
replaces or deletes an object.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

PREFIX = "ai/levelify/"
PATH_RE = re.compile(r"^ai/levelify/[A-Za-z0-9._/-]+$")
LINE_RE = re.compile(r"^([0-9a-f]{64})  (\S+)$")
CONTENT_TYPES = {
    ".aar": "application/octet-stream",
    ".jar": "application/java-archive",
    ".pom": "application/xml",
    ".xml": "application/xml",
    ".module": "application/json",
}


def fail(message):
    print(f"::error::upload-bundle: {message}")
    sys.exit(1)


class StrictParser(argparse.ArgumentParser):
    def error(self, message):
        fail(message)


def parse_args(argv):
    parser = StrictParser(prog="upload_bundle.py", add_help=False)
    parser.add_argument("files_dir")
    parser.add_argument("sums_path")
    parser.add_argument("endpoint")
    parser.add_argument("bucket")
    parser.add_argument("--published", action="append", default=[], metavar="SHA256SUMS")
    return parser.parse_args(argv[1:])


def safe_path(path):
    parts = path.split("/")
    return (
        PATH_RE.match(path) is not None
        and not path.startswith("/")
        and all(part not in ("", ".", "..") for part in parts)
    )


def read_sums(sums_path):
    try:
        with open(sums_path, "rb") as handle:
            raw = handle.read()
    except OSError as error:
        fail(f"cannot read {sums_path}: {error}")
    if not raw:
        fail(f"{sums_path} lists no paths")
    if not raw.endswith(b"\n"):
        fail(f"{sums_path} must end with a line break")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as error:
        fail(f"{sums_path} is not ASCII: {error}")
    expected = {}
    for number, line in enumerate(text.split("\n")[:-1], start=1):
        match = LINE_RE.match(line)
        if match is None:
            fail(f"{sums_path} line {number} is not '<sha256>  <path>'")
        digest, path = match.groups()
        if not safe_path(path):
            fail(f"{sums_path} line {number} has a path outside ai/levelify/: {path}")
        if path in expected:
            fail(f"{sums_path} lists {path} twice")
        expected[path] = digest
    if not expected:
        fail(f"{sums_path} lists no paths")
    return expected


def sha256_file(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def local_files(files_dir):
    found = set()
    for root, dirs, files in os.walk(files_dir):
        for name in files:
            full = os.path.join(root, name)
            if os.path.islink(full) or not os.path.isfile(full):
                fail(f"{full} is not a regular file")
            found.add(os.path.relpath(full, files_dir).replace(os.sep, "/"))
    return found


def aws(endpoint, *args):
    command = ["aws", "--endpoint-url", endpoint, "--no-cli-pager", "s3api", *args]
    return subprocess.run(command, capture_output=True, text=True)


def list_keys(endpoint, bucket):
    keys = set()
    token = None
    while True:
        args = ["list-objects-v2", "--bucket", bucket, "--prefix", PREFIX, "--output", "json"]
        if token is not None:
            args += ["--continuation-token", token]
        result = aws(endpoint, *args)
        if result.returncode != 0:
            fail(f"cannot list the bucket: {result.stderr.strip()}")
        if not result.stdout.strip():
            break
        data = json.loads(result.stdout)
        keys.update(item["Key"] for item in data.get("Contents", []) or [])
        if not data.get("IsTruncated"):
            break
        token = data.get("NextContinuationToken")
        if not token:
            fail("bucket listing was truncated without a continuation token")
    return keys


def upload_order(paths):
    # Version directories first (the planner before the kit, as the kit depends on it),
    # then each module's maven-metadata.xml and its sidecars.
    def key(path):
        is_metadata = "/maven-metadata.xml" in path
        return (is_metadata, path)

    return sorted(paths, key=key)


def content_type(path):
    for suffix, kind in CONTENT_TYPES.items():
        if path.endswith(suffix):
            return kind
    return "text/plain"


def main(argv):
    args = parse_args(argv)
    files_dir, sums_path, endpoint, bucket = args.files_dir, args.sums_path, args.endpoint, args.bucket
    expected = read_sums(sums_path)

    published = {}
    for published_path in args.published:
        entries = read_sums(published_path)
        for path, digest in entries.items():
            if path in published:
                fail(f"{path} appears in more than one published list; nothing was written")
            published[path] = digest

    overlap = sorted(set(expected) & set(published))
    if overlap:
        fail(f"path(s) appear in both the release list and a published list; nothing was written: {overlap}")

    found = local_files(files_dir)
    if found != set(expected):
        fail(
            "the verified files differ from SHA256SUMS: "
            f"extra {sorted(found - set(expected))}, missing {sorted(set(expected) - found)}"
        )
    for path, digest in expected.items():
        if sha256_file(os.path.join(files_dir, path)) != digest:
            fail(f"{path} no longer matches SHA256SUMS")

    allowed = set(expected) | set(published)
    existing = list_keys(endpoint, bucket)
    unexpected = sorted(existing - allowed)
    if unexpected:
        fail(f"the bucket holds keys this release does not list; nothing was written: {unexpected}")

    missing_published = sorted(set(published) - existing)
    if missing_published:
        fail(
            "the bucket is missing earlier published key(s); "
            f"refusing to proceed, and nothing was written: {missing_published}"
        )

    present = []
    published_ok = []
    with tempfile.TemporaryDirectory() as scratch:
        for path in sorted(existing):
            copy = os.path.join(scratch, "existing")
            result = aws(endpoint, "get-object", "--bucket", bucket, "--key", path, copy)
            if result.returncode != 0:
                fail(f"cannot read the existing {path}: {result.stderr.strip()}")
            actual = sha256_file(copy)
            os.remove(copy)
            want = published[path] if path in published else expected[path]
            if actual != want:
                fail(
                    f"{path} is already published with SHA-256 {actual}, not {want}; "
                    "refusing to overwrite it, and nothing was written"
                )
            if path in published:
                published_ok.append(path)
            else:
                present.append(path)

    to_upload = upload_order(set(expected) - set(present))
    if args.published:
        print(
            f"already published with the same bytes: {len(present)}; "
            f"earlier published left alone: {len(published_ok)}; to upload: {len(to_upload)}"
        )
    else:
        print(f"already published with the same bytes: {len(present)}; to upload: {len(to_upload)}")

    uploaded = []
    for path in to_upload:
        source = os.path.join(files_dir, path)
        with open(source, "rb") as handle:
            md5 = base64.b64encode(hashlib.md5(handle.read()).digest()).decode("ascii")
        result = aws(
            endpoint,
            "put-object",
            "--bucket", bucket,
            "--key", path,
            "--body", source,
            "--if-none-match", "*",
            "--content-md5", md5,
            "--content-type", content_type(path),
        )
        if result.returncode != 0:
            fail(f"the bucket refused {path} (it was not replaced): {result.stderr.strip()}")
        uploaded.append(path)
        print(f"uploaded {path}")

    after = list_keys(endpoint, bucket)
    if after != allowed:
        fail(
            "after the upload the bucket's keys differ from the expected lists: "
            f"extra {sorted(after - allowed)}, missing {sorted(allowed - after)}"
        )

    if args.published:
        summary_line = (
            f"{len(uploaded)} uploaded, {len(present)} already present with the same bytes, "
            f"{len(published_ok)} earlier published left alone, 0 replaced."
        )
    else:
        summary_line = (
            f"{len(uploaded)} uploaded, {len(present)} already present with the same bytes, "
            "0 replaced."
        )
    lines = [
        "## Upload to the bucket",
        "",
        summary_line,
        "",
        "| Path | SHA-256 | Result |",
        "| --- | --- | --- |",
    ]
    for path in sorted(expected):
        state = "uploaded" if path in uploaded else "already present, same bytes"
        lines.append(f"| `{path}` | `{expected[path]}` | {state} |")
    record = "\n".join(lines) + "\n"
    print(record)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(record)


if __name__ == "__main__":
    main(sys.argv)
